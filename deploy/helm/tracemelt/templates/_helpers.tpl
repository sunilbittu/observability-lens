{{- define "tracemelt.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "tracemelt.labels" -}}
app.kubernetes.io/name: {{ include "tracemelt.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end -}}

{{- define "tracemelt.postgresEnv" -}}
- name: TRACEMELT_POSTGRES_HOST
  value: postgres
- name: TRACEMELT_POSTGRES_DB
  value: tracemelt
- name: TRACEMELT_POSTGRES_USER
  value: tracemelt
- name: TRACEMELT_POSTGRES_PASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ required "existingSecret is required" .Values.existingSecret }}
      key: postgres-password
{{- end -}}

{{- define "tracemelt.clickhouseEnv" -}}
- name: TRACEMELT_CLICKHOUSE_HOST
  value: clickhouse
- name: TRACEMELT_CLICKHOUSE_DB
  value: otel
{{- end -}}

{{- define "tracemelt.podOptions" -}}
{{- with .Values.nodeSelector }}
nodeSelector: {{- toYaml . | nindent 2 }}
{{- end }}
{{- with .Values.affinity }}
affinity: {{- toYaml . | nindent 2 }}
{{- end }}
{{- with .Values.tolerations }}
tolerations: {{- toYaml . | nindent 2 }}
{{- end }}
{{- end -}}

{{/* .Values.affinity wins; otherwise prefer one replica per node. */}}
{{- define "tracemelt.spreadAffinity" -}}
{{- if .root.Values.affinity -}}
{{- toYaml .root.Values.affinity -}}
{{- else -}}
podAntiAffinity:
  preferredDuringSchedulingIgnoredDuringExecution:
    - weight: 100
      podAffinityTerm:
        topologyKey: kubernetes.io/hostname
        labelSelector:
          matchLabels:
            app.kubernetes.io/name: {{ .name }}
            app.kubernetes.io/instance: {{ .root.Release.Name }}
{{- end -}}
{{- end -}}
