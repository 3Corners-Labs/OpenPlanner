{{/* The image reference in the values: a digest wins over a tag; one of them is required. */}}
{{- define "openplanner.valuesImage" -}}
{{- if .Values.image.digest -}}
{{ .Values.image.repository }}@{{ .Values.image.digest }}
{{- else -}}
{{ .Values.image.repository }}:{{ required "image.tag (for example 0.4.0) or image.digest is required" .Values.image.tag }}
{{- end -}}
{{- end -}}

{{/*
The image that runs. With the cluster updater on (ADR 0114 point 12) the updater, not the values,
chose the running version: its annotations on the live Deployment name the digest it switched
to, and a later `helm upgrade` keeps that digest, so changing another value never takes the
database back to an older version. A newer release in image.tag still wins (moving by hand);
`helm template` has no cluster and renders the values.
*/}}
{{- define "openplanner.image" -}}
{{- $image := include "openplanner.valuesImage" . -}}
{{- if .Values.updater.enabled -}}
{{- $live := lookup "apps/v1" "Deployment" .Release.Namespace .Release.Name -}}
{{- $notes := dig "metadata" "annotations" (dict) $live -}}
{{- $running := toString (default "" (index $notes "openplanner.nl/running-image")) -}}
{{- $version := toString (default "" (index $notes "openplanner.nl/running-version")) -}}
{{- $versionRe := "^[0-9]{1,6}\\.[0-9]{1,6}\\.[0-9]{1,6}(-rc\\.[0-9]{1,4})?$" -}}
{{- if and (hasPrefix (printf "%s@sha256:" .Values.image.repository) $running) (regexMatch $versionRe $version) -}}
{{- $tag := toString .Values.image.tag -}}
{{- if not (and (regexMatch $versionRe $tag) (semverCompare (printf "> %s" $version) $tag)) -}}
{{- $image = $running -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{ $image }}
{{- end -}}

{{/* The signer the cluster updater accepts (ADR 0006, ADR 0067): this repository's main
workflow, at a release tag, and with signer.candidates also on main, where candidates are signed. */}}
{{- define "openplanner.updaterIdentity" -}}
{{- $repository := .Values.updater.signer.repository -}}
{{- if not (regexMatch "^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$" $repository) -}}
{{- fail "updater.signer.repository must be owner/repository, for example 3Corners-Labs/OpenPlanner" -}}
{{- end -}}
{{- $escaped := replace "." "\\." $repository -}}
{{- $refs := ternary "(heads/main|tags/v[0-9]+\\.[0-9]+\\.[0-9]+)" "tags/v[0-9]+\\.[0-9]+\\.[0-9]+" (eq (toString .Values.updater.signer.candidates) "true") -}}
^https://github\.com/{{ $escaped }}/\.github/workflows/main\.yml@refs/{{ $refs }}$
{{- end -}}

{{- define "openplanner.labels" -}}
app.kubernetes.io/name: openplanner
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "openplanner.selector" -}}
app.kubernetes.io/name: openplanner
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{/* Settings shared by web and worker. */}}
{{- define "openplanner.env" -}}
- name: PUBLIC_BASE_URL
  value: {{ required "publicBaseUrl is required (https://...)" .Values.publicBaseUrl | quote }}
{{- if .Values.webhookIngress.enabled }}
- name: WEBHOOK_BASE_URL
  value: {{ printf "https://%s" .Values.webhookIngress.host | quote }}
{{- end }}
{{- range $name, $value := .Values.env }}
- name: {{ $name }}
  value: {{ $value | quote }}
{{- end }}
{{- range .Values.secretKeys }}
- name: {{ . }}_FILE
  value: /run/secrets/{{ . }}
{{- end }}
{{- end -}}

{{- define "openplanner.mounts" -}}
- {name: data, mountPath: /srv/data}
- {name: tmp, mountPath: /tmp}
- {name: secrets, mountPath: /run/secrets, readOnly: true}
{{- end -}}

{{- define "openplanner.securityContext" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
runAsNonRoot: true
capabilities:
  drop: [ALL]
seccompProfile:
  type: RuntimeDefault
{{- end -}}


{{/*
Who the application trusts X-Forwarded-For from (FORWARDED_ALLOW_IPS): the ingress pinned as single
addresses (ingressAddresses, ADR 0124 step 5b), else forwardedAllowIps as written.
*/}}
{{- define "openplanner.trust" -}}
{{- if .Values.ingressAddresses -}}{{ join "," .Values.ingressAddresses }}{{- else -}}{{ .Values.forwardedAllowIps }}{{- end -}}
{{- end -}}

{{/*
Whether the trust (openplanner.trust) names single hosts only, read as the application reads it
(app/domain/webhook_sources.py, ProxyChain.standing_faults): comma separated, and each entry an
IPv4 address with no suffix or /32, or an IPv6 address in hex groups with no suffix or /128. `*`,
a range and an entry that is no address (a name, a socket path) are not single hosts: any pod
could then say
who the caller is, or who is trusted is unknown, and the webhook gate refuses every address that
has a list of source networks (ADR 0124 point 4, source_unknown). tests/deploy/test_helm_chart.py
holds the two readings to one table.
*/}}
{{- define "openplanner.trustIsSingleHosts" -}}
{{- $trust := include "openplanner.trust" . -}}
{{- $single := and (ne (trim $trust) "") (not .Values.allowAnyForwarder) -}}
{{- $octet := "(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])" -}}
{{- $v4 := printf "^%s(\\.%s){3}(/32)?$" $octet $octet -}}
{{- $g := "[0-9A-Fa-f]{1,4}" -}}
{{- $v6forms := list
  (printf "(%s:){7}%s" $g $g)
  (printf "(%s:){1,7}:" $g)
  (printf "(%s:){1,6}:%s" $g $g)
  (printf "(%s:){1,5}(:%s){1,2}" $g $g)
  (printf "(%s:){1,4}(:%s){1,3}" $g $g)
  (printf "(%s:){1,3}(:%s){1,4}" $g $g)
  (printf "(%s:){1,2}(:%s){1,5}" $g $g)
  (printf "%s:(:%s){1,6}" $g $g)
  (printf ":((:%s){1,7}|:)" $g) -}}
{{- $v6 := printf "^(%s)(/128)?$" (join "|" $v6forms) -}}
{{- range splitList "," $trust -}}
{{- $entry := trim . -}}
{{- if and $entry (not (or (regexMatch $v4 $entry) (regexMatch $v6 $entry))) -}}
{{- $single = false -}}
{{- end -}}
{{- end -}}
{{- if $single -}}true{{- end -}}
{{- end -}}

{{/* The values pydantic reads as true for a boolean setting. */}}
{{- define "openplanner.truthy" -}}
{{- if has (lower (toString .)) (list "true" "1" "yes" "on" "t" "y") -}}true{{- end -}}
{{- end -}}

{{/* Fail the render on a combination of values that cannot work (ADR 0114, ADR 0124 step 5a). */}}
{{- define "openplanner.checks" -}}
{{- if and .Values.ingressAddresses (ne (trim .Values.forwardedAllowIps) "") -}}
{{- fail "ingressAddresses and forwardedAllowIps are two ways to name the ingress: set one" -}}
{{- end -}}
{{- if and .Values.ingressAddresses (or .Values.networkPolicy.ingressNamespaceLabels .Values.networkPolicy.ingressPodLabels) -}}
{{- fail "ingressAddresses names the ingress as the policy's peers: networkPolicy.ingressNamespaceLabels and ingressPodLabels would be ignored, so set one way" -}}
{{- end -}}
{{- if and .Values.ingressAddresses .Values.allowAnyForwarder -}}
{{- fail "ingressAddresses pins the ingress and allowAnyForwarder trusts every sender: set one" -}}
{{- end -}}
{{- if and .Values.ingressAddresses (not (include "openplanner.trustIsSingleHosts" .)) -}}
{{- fail "ingressAddresses must be single addresses (an IPv4 or IPv6 address, or /32 or /128): a range is what forwardedAllowIps is for" -}}
{{- end -}}
{{- if and (eq (trim (include "openplanner.trust" .)) "") (not .Values.allowAnyForwarder) -}}
{{- fail "forwardedAllowIps or ingressAddresses is required: the ingress controller's pod addresses (or set allowAnyForwarder: true knowingly)" -}}
{{- end -}}
{{- if and (include "openplanner.truthy" (default "" (index .Values.env "WEBHOOK_SOURCE_NETWORKS_REQUIRED"))) (not (include "openplanner.trustIsSingleHosts" .)) -}}
{{- fail "env.WEBHOOK_SOURCE_NETWORKS_REQUIRED is on, but the trust (ingressAddresses or forwardedAllowIps) is not single hosts: every webhook would be refused as source_unknown. Pin the ingress to single addresses, or leave the switch off and keep the list at the edge (docs/kubernetes.md, Webhook source networks and the ingress)" -}}
{{- end -}}
{{- with .Values.webhookIngress -}}
{{- if .enabled -}}
{{- $host := required "webhookIngress.host is required with webhookIngress.enabled" .host -}}
{{- if eq $host $.Values.ingress.host -}}
{{- fail "webhookIngress.host must differ from ingress.host: the webhook host serves /webhooks/* only" -}}
{{- end -}}
{{- $_ := required "webhookIngress.tlsSecretName is required: the platforms only call https on port 443" .tlsSecretName -}}
{{- if hasKey $.Values.env "WEBHOOK_BASE_URL" -}}
{{- fail "env.WEBHOOK_BASE_URL is set by the chart from webhookIngress.host; remove it from env" -}}
{{- end -}}
{{- if empty .routes -}}
{{- fail "webhookIngress.routes needs at least one route, for example {path: /webhooks}" -}}
{{- end -}}
{{- range .routes -}}
{{- if not (regexMatch "^/webhooks(/[A-Za-z0-9_~-][A-Za-z0-9._~-]*)*$" (toString .path)) -}}
{{- fail (printf "webhookIngress.routes: %v is not under /webhooks; the webhook host serves nothing else" .path) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
