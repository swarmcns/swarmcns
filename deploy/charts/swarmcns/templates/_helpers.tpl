{{/*
Expand the name of the chart.
*/}}
{{- define "swarmcns.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/*
Create a default fully qualified app name.
*/}}
{{- define "swarmcns.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
Resolve the single target namespace (defaults to .Release.Namespace).
*/}}
{{- define "swarmcns.namespace" -}}
{{- if .Values.namespace.name -}}
{{- .Values.namespace.name -}}
{{- else -}}
{{- .Release.Namespace -}}
{{- end -}}
{{- end -}}

{{/*
Fail-closed validation guard for single-namespace RFC-1123 naming and Postgres TLS mode.
*/}}
{{- define "swarmcns.validate" -}}
{{- $ns := include "swarmcns.namespace" . -}}
{{- if or (not (regexMatch "^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$" $ns)) (has $ns (list "kube-system" "kube-public" "kube-node-lease")) -}}
{{- fail (printf "Invalid target namespace %q: must be a non-reserved RFC-1123 DNS label." $ns) -}}
{{- end -}}
{{- $pgMode := default "bundled" .Values.postgres.mode -}}
{{- if not (has $pgMode (list "bundled" "external")) -}}
{{- fail (printf "Invalid postgres.mode %q: must be bundled or external." $pgMode) -}}
{{- end -}}
{{- if eq $pgMode "external" -}}
{{- if not (trim (default "" .Values.postgres.external.host)) -}}
{{- fail "External Postgres requires a non-empty postgres.external.host when postgres.mode is external." -}}
{{- end -}}
{{- $sslMode := default "" .Values.postgres.external.sslMode | lower -}}
{{- if not (has $sslMode (list "require" "verify-ca" "verify-full")) -}}
{{- fail (printf "External Postgres requires postgres.external.sslMode in [require, verify-ca, verify-full], got %q." $sslMode) -}}
{{- end -}}
{{- end -}}
{{- $secretsMode := default "k8s-secret" .Values.secrets.mode -}}
{{- if not (has $secretsMode (list "k8s-secret" "external-secrets")) -}}
{{- fail (printf "Invalid secrets.mode %q: must be k8s-secret or external-secrets." $secretsMode) -}}
{{- end -}}
{{- $secModeVal := int (default 256 .Values.secrets.secretDefaultMode) -}}
{{- if or (lt $secModeVal 0) (gt $secModeVal 256) -}}
{{- fail (printf "Invalid secrets.secretDefaultMode %d: must be between 0 and 256 (0400 octal)." $secModeVal) -}}
{{- end -}}
{{- if eq $secretsMode "external-secrets" -}}
{{- $storeKind := default "" .Values.secrets.externalSecrets.secretStoreRef.kind -}}
{{- if ne $storeKind "SecretStore" -}}
{{- fail (printf "ExternalSecrets must use namespace-scoped SecretStore (got %q); ClusterSecretStore is blocked." $storeKind) -}}
{{- end -}}
{{- end -}}
{{- range (.Values.secrets.externalSecrets.llmKeyNames | default list) -}}
{{- if not (regexMatch "^[A-Z][A-Z0-9_]{1,63}$" (toString .)) -}}
{{- fail (printf "Invalid secrets.externalSecrets.llmKeyNames entry %q: must match ^[A-Z][A-Z0-9_]{1,63}$." (toString .)) -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
Create chart name and version as used by the chart label.
*/}}
{{- define "swarmcns.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/*
Common labels applied to every resource.
*/}}
{{- define "swarmcns.labels" -}}
helm.sh/chart: {{ include "swarmcns.chart" . }}
{{ include "swarmcns.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: swarmcns
{{- end -}}

{{/*
Selector labels.
*/}}
{{- define "swarmcns.selectorLabels" -}}
app.kubernetes.io/name: {{ include "swarmcns.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{/*
Component selector labels.
*/}}
{{- define "swarmcns.componentSelectorLabels" -}}
{{ include "swarmcns.selectorLabels" .root }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{/*
Name of the shared ServiceAccount.
*/}}
{{- define "swarmcns.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "swarmcns.fullname" .) .Values.serviceAccount.name -}}
{{- else -}}
{{- default "default" .Values.serviceAccount.name -}}
{{- end -}}
{{- end -}}

{{/*
Format a container image reference with optional immutable digest.
*/}}
{{- define "swarmcns.image" -}}
{{- $registry := trimSuffix "/" (default .root.Values.imageRegistry .image.registry) -}}
{{- $repo := trimPrefix "/" .image.repository -}}
{{- if .image.digest -}}
{{- printf "%s/%s@%s" $registry $repo .image.digest -}}
{{- else -}}
{{- $tag := default .root.Chart.AppVersion .image.tag -}}
{{- printf "%s/%s:%s" $registry $repo $tag -}}
{{- end -}}
{{- end -}}

{{/*
Resolve Postgres host based on postgres.mode.
*/}}
{{- define "swarmcns.postgresHost" -}}
{{- if eq .Values.postgres.mode "external" -}}
{{- .Values.postgres.external.host -}}
{{- else -}}
{{- printf "%s-postgres" (include "swarmcns.fullname" .) -}}
{{- end -}}
{{- end -}}

{{/*
Resolve Postgres port based on postgres.mode.
*/}}
{{- define "swarmcns.postgresPort" -}}
{{- if eq .Values.postgres.mode "external" -}}
{{- .Values.postgres.external.port | toString -}}
{{- else -}}
{{- .Values.postgres.bundled.service.port | toString -}}
{{- end -}}
{{- end -}}

{{/*
Resolve Postgres database name based on postgres.mode.
*/}}
{{- define "swarmcns.postgresDatabase" -}}
{{- if eq .Values.postgres.mode "external" -}}
{{- .Values.postgres.external.database -}}
{{- else -}}
{{- .Values.postgres.bundled.database -}}
{{- end -}}
{{- end -}}

{{/*
Resolve Postgres SSL mode based on postgres.mode.
*/}}
{{- define "swarmcns.postgresSslMode" -}}
{{- if eq .Values.postgres.mode "external" -}}
{{- .Values.postgres.external.sslMode | lower -}}
{{- else -}}
{{- "disable" -}}
{{- end -}}
{{- end -}}

{{/*
Resolve per-component isolated Secret names derived from secrets.existingSecretName.
*/}}
{{- define "swarmcns.mcpSecretName" -}}
{{- default (printf "%s-mcp" .Values.secrets.existingSecretName) .Values.secrets.mcpSecretName -}}
{{- end -}}

{{- define "swarmcns.campaignsSecretName" -}}
{{- default (printf "%s-campaigns" .Values.secrets.existingSecretName) .Values.secrets.campaignsSecretName -}}
{{- end -}}

{{- define "swarmcns.enclavesSecretName" -}}
{{- default (printf "%s-enclaves" .Values.secrets.existingSecretName) .Values.secrets.enclavesSecretName -}}
{{- end -}}

{{- define "swarmcns.postgresSecretName" -}}
{{- default (printf "%s-postgres" .Values.secrets.existingSecretName) .Values.secrets.postgresSecretName -}}
{{- end -}}
