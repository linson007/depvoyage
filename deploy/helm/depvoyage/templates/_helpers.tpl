{{- define "depvoyage.name" -}}
{{- .Release.Name | trunc 50 | trimSuffix "-" -}}
{{- end -}}
{{- define "depvoyage.image" -}}
{{ required "Set image.repository" .Values.image.repository }}:{{ required "Set image.tag" .Values.image.tag }}
{{- end -}}
{{- define "depvoyage.labels" -}}
app.kubernetes.io/name: depvoyage
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}
{{- define "depvoyage.pod" -}}
automountServiceAccountToken: false
{{- with .Values.imagePullSecrets }}
imagePullSecrets: {{- toYaml . | nindent 2 }}
{{- end }}
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  runAsGroup: 10001
  fsGroup: 10001
  fsGroupChangePolicy: OnRootMismatch
  seccompProfile: {type: RuntimeDefault}
{{- end -}}
{{- define "depvoyage.container" -}}
image: {{ include "depvoyage.image" . }}
imagePullPolicy: {{ .Values.image.pullPolicy }}
securityContext:
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities: {drop: [ALL]}
{{- end -}}
{{- define "depvoyage.store" -}}
- name: DEPVOYAGE_STORE
  valueFrom:
    secretKeyRef: {name: {{ .Values.store.secretName }}, key: url}
{{- end -}}
