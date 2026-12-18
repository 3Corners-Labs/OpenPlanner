{{/* The image reference: a digest wins over a tag; one of them is required. */}}
{{- define "openplanner.image" -}}
{{- if .Values.image.digest -}}
{{ .Values.image.repository }}@{{ .Values.image.digest }}
{{- else -}}
{{ .Values.image.repository }}:{{ required "image.tag (for example 0.4.0) or image.digest is required" .Values.image.tag }}
{{- end -}}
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
Whether forwardedAllowIps names single hosts only (an address, or a /32 or /128 range). Wider
trust means any pod in the range could say who the caller is, and the webhook gate then refuses
every address that has a list of source networks (ADR 0124 point 4, source_unknown).
*/}}
{{- define "openplanner.trustIsSingleHosts" -}}
{{- $single := and (ne .Values.forwardedAllowIps "") (not .Values.allowAnyForwarder) -}}
{{- range regexSplit "[,\\s]+" (trim .Values.forwardedAllowIps) -1 -}}
{{- if eq . "*" -}}
{{- $single = false -}}
{{- else if contains "/" . -}}
{{- $bits := last (splitList "/" .) -}}
{{- if not (or (eq $bits "32") (eq $bits "128")) -}}
{{- $single = false -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- if $single -}}true{{- end -}}
{{- end -}}

{{/* Fail the render on a combination of values that cannot work (ADR 0124 step 5a). */}}
{{- define "openplanner.checks" -}}
{{- $required := lower (toString (default "" (index .Values.env "WEBHOOK_SOURCE_NETWORKS_REQUIRED"))) -}}
{{- if and (has $required (list "true" "1" "yes" "on")) (not (include "openplanner.trustIsSingleHosts" .)) -}}
{{- fail "env.WEBHOOK_SOURCE_NETWORKS_REQUIRED is on, but forwardedAllowIps is wider than single hosts: every webhook would be refused as source_unknown. Pin the ingress to single addresses, or leave the switch off and keep the list at the edge (docs/kubernetes.md, Public webhooks on a host of their own)" -}}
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
