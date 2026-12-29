# shellcheck shell=bash
# Offline release bundles on the host (ADR 0116 point 11); sourced by scripts/install.sh and by
# the host updater, which installs a copy of this file next to itself. A bundle is the archive
# scripts/release_bundle.py writes: signed checksums, the release index, and both images.
#
#   announce   read only the small signed head of a bundle (SHA256SUMS, its signature, bundle.env,
#              index.json): the release index goes to the worker, so the portal offers the
#              release without anyone reading the images
#   stage      unpack a whole bundle (regular files only, no path leaves the directory), verify the
#              signature of SHA256SUMS with the release workflow's certificate identity, check
#              every file against it
#   load       docker load of the two image archives, tagged <image>:<version>
#
# Trust: the signature on SHA256SUMS is checked against the same certificate identity as an image
# pulled from the registry (ADR 0006) and against Sigstore's trusted root held on this host
# (cosign's TUF cache, filled by `cosign initialize` while online, or the file named in
# BUNDLE_TRUSTED_ROOT); nothing in the bundle says whom to trust. Callers define log() and
# OIDC_ISSUER. Return codes: 0 ok, 1 not verified (refuse), 2 not a usable bundle for this
# request (missing, malformed, another version).

BUNDLE_VERSION_RE='^[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}$'
BUNDLE_IMAGE_RE='^[a-z0-9./_-]+$'
BUNDLE_HEAD=(SHA256SUMS SHA256SUMS.sigstore.json bundle.env index.json)
BUNDLE_INDEX_IN_WEB=/srv/data/release-index.json

# The file name of the bundle of VERSION below a source directory.
bundle_file() { printf '%s/openplanner-bundle-%s.tar' "$1" "$2"; }

# sha256 check of the lines on stdin, relative to the current directory.
bundle_check_sums() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum -c --quiet -; else shasum -a 256 -c --quiet -; fi
}

# bundle_value DIR KEY: a value of bundle.env, which is read with a pattern and never sourced.
bundle_value() { sed -n "s/^$2=//p" "$1/bundle.env" | head -n 1; }

# bundle_entries_ok FILE: every member a plain file with a relative name that stays below the
# directory it is unpacked into (no link, device, absolute path or `..`).
bundle_entries_ok() {
  local line name
  while IFS= read -r line; do
    [[ $line == -* ]] || return 1
  done < <(tar -tvf "$1" 2>/dev/null)
  while IFS= read -r name; do
    [[ $name =~ ^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$ && /$name/ != */../* ]] || return 1
  done < <(tar -tf "$1" 2>/dev/null)
}

# bundle_signed DIR REGEXP: SHA256SUMS carries a signature of the release workflow.
bundle_signed() {
  local trusted=()
  [[ -z ${BUNDLE_TRUSTED_ROOT:-} ]] || trusted=(--trusted-root "$BUNDLE_TRUSTED_ROOT")
  [[ -f $1/SHA256SUMS && -f $1/SHA256SUMS.sigstore.json ]] || return 1
  cosign verify-blob ${trusted[@]+"${trusted[@]}"} --bundle "$1/SHA256SUMS.sigstore.json" \
    --certificate-identity-regexp "$2" --certificate-oidc-issuer "$OIDC_ISSUER" \
    "$1/SHA256SUMS" >/dev/null 2>&1
}

# bundle_extract_head FILE DEST: only the four head members, stopping at the first match of each
# (GNU tar --occurrence, bsdtar -q), so a multi-gigabyte archive is not read to its end.
bundle_extract_head() {
  local stop=-q
  grep -q GNU <<<"$(tar --version 2>/dev/null)" && stop=--occurrence=1
  tar -xf "$1" -C "$2" --no-same-owner --no-same-permissions "$stop" "${BUNDLE_HEAD[@]}" 2>/dev/null
}

# bundle_announce FILE DEST REGEXP: unpack only the head of FILE into DEST and verify it. FILE is
# not listed first (that would read it to its end, twice, on every run): only the four named
# members are extracted, and each must come out as a regular file, nothing else in DEST.
bundle_announce() {
  local file=$1 dest=$2 name
  [[ -f $file ]] || return 2
  rm -rf "$dest" && mkdir -p "$dest" || return 1
  bundle_extract_head "$file" "$dest" || return 2
  for name in "${BUNDLE_HEAD[@]}"; do
    [[ -f $dest/$name && ! -L $dest/$name ]] || return 2
  done
  [[ -z $(find "$dest" ! -type f ! -type d) ]] || return 2
  bundle_signed "$dest" "$3" || return 1
  for name in bundle.env index.json; do
    (cd "$dest" && grep "  $name\$" SHA256SUMS | bundle_check_sums) || return 1
  done
  [[ $(bundle_value "$dest" VERSION) =~ $BUNDLE_VERSION_RE ]] || return 2
}

# bundle_stage FILE DEST REGEXP [VERSION]: unpack and verify the whole bundle. With VERSION, a
# bundle of another version is refused as not usable (2). FILE may be writable by someone else
# (an upload directory), so everything works on a private copy that cannot change between the
# check and the extraction.
bundle_stage() {
  local file=$1 dest=$2 version=${4:-} copy="$2.tar" listed found code=0
  [[ -f $file ]] || return 2
  rm -rf "$dest" "$copy" && mkdir -p "$dest" || return 1
  cp "$file" "$copy" || return 1
  bundle_stage_copy "$copy" "$dest" "$3" "$version" || code=$?
  rm -f "$copy"
  return "$code"
}

bundle_stage_copy() { # bundle_stage_copy COPY DEST REGEXP VERSION
  local copy=$1 dest=$2 version=$4 listed found
  bundle_entries_ok "$copy" || return 2
  tar -xf "$copy" -C "$dest" --no-same-owner --no-same-permissions 2>/dev/null || return 2
  [[ -z $(find "$dest" ! -type f ! -type d) ]] || return 2
  bundle_signed "$dest" "$3" || return 1
  (cd "$dest" && bundle_check_sums <SHA256SUMS) || return 1
  # Nothing may be in the directory that the signed sums do not list; the two signature files are
  # exempt at the top level only.
  listed=$(cd "$dest" && sed 's/^[0-9a-f]*  //' SHA256SUMS | sort)
  found=$(cd "$dest" && find . -type f ! -path ./SHA256SUMS ! -path ./SHA256SUMS.sigstore.json | sed 's|^\./||' | sort)
  [[ $listed == "$found" ]] || return 1
  [[ $(bundle_value "$dest" VERSION) =~ $BUNDLE_VERSION_RE ]] || return 2
  [[ -z $version || $(bundle_value "$dest" VERSION) == "$version" ]] || return 2
  [[ -f $dest/images/app.tar && -f $dest/images/proxy.tar ]] || return 2
}

# bundle_publish_index DEST: the release index of a verified bundle into the data volume, where the
# worker reads it (UPDATE_INDEX_URL=file://$BUNDLE_INDEX_IN_WEB). The caller defines compose().
bundle_publish_index() { compose cp "$1/index.json" "web:$BUNDLE_INDEX_IN_WEB" >/dev/null 2>&1; }

# bundle_load DEST APP_IMAGE PROXY_IMAGE WITH_PROXY: load the image archives of a staged and
# verified bundle and tag them <image>:<version>; the archives are removed after loading.
bundle_load() {
  local dest=$1 version tar image
  version=$(bundle_value "$dest" VERSION)
  [[ $version =~ $BUNDLE_VERSION_RE && $2 =~ $BUNDLE_IMAGE_RE && $3 =~ $BUNDLE_IMAGE_RE ]] || return 2
  for tar in app proxy; do
    image=$2
    [[ $tar == app ]] || image=$3
    [[ $tar == app || $4 == 1 ]] || continue
    bundle_load_one "$dest/images/$tar.tar" "$image" "$version" || return 1
    rm -f "$dest/images/$tar.tar"
  done
}

# bundle_load_one ARCHIVE IMAGE VERSION
bundle_load_one() {
  local output ref
  output=$(docker load -i "$1" 2>&1) || return 1
  ref=$(printf '%s\n' "$output" | sed -n -e 's/^Loaded image: //p' -e 's/^Loaded image ID: //p' | tail -n 1)
  [[ -n $ref ]] || return 1
  [[ $ref == "$2:$3" ]] || docker tag "$ref" "$2:$3" || return 1
}
