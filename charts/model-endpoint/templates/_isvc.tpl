{{- /* One endpoint. Platform-owned: probes, security, metrics, labels. Team-owned: model, version, size, latency target. */ -}}
{{- define "model-endpoint.isvc" -}}
apiVersion: serving.kserve.io/v1beta1
kind: InferenceService
metadata:
  name: {{ .name }}
  labels:
    app.kubernetes.io/managed-by: model-hosting
    model-hosting/team: {{ .root.Values.team }}
    model-hosting/role: {{ .role }}
    model-hosting/model-version: {{ .version | quote }}
  annotations:
    serving.kserve.io/deploymentMode: Standard
    {{- if and (eq .role "stable") .root.Values.schedule }}
    serving.kserve.io/autoscalerClass: external   # KEDA owns the replica count (templates/schedule.yaml)
    {{- else }}
    serving.kserve.io/autoscalerClass: hpa
    {{- end }}
    model-hosting/owner: {{ .root.Values.owner | quote }}
    model-hosting/latency-p95-ms: {{ .root.Values.latency_p95_ms | quote }}
spec:
  predictor:
    minReplicas: {{ .root.Values.replicas.min }}
    maxReplicas: {{ .root.Values.replicas.max }}
    scaleMetric: cpu                             # the annotation form was ignored in Standard mode (HPA showed 80%)
    scaleTarget: {{ .root.Values.cpuTargetPercent }}
    labels:
      model-hosting/team: {{ .root.Values.team }}
      model-hosting/model-version: {{ .version | quote }}
    securityContext:
      runAsNonRoot: true
      runAsUser: 1000
      seccompProfile: {type: RuntimeDefault}
    containers:
      - name: kserve-container
        image: {{ .root.Values.image }}
        imagePullPolicy: Never
        env:
          - {name: MODEL_NAME, value: {{ .root.Values.model | quote }}}
          - {name: MODEL_VERSION, value: {{ .version | quote }}}
          - {name: MLFLOW_TRACKING_URI, value: {{ .root.Values.mlflowTrackingUri | quote }}}
          - {name: EXTRA_LATENCY_MS, value: {{ .latency | quote }}}
        ports:
          - {containerPort: 8080, protocol: TCP}
        readinessProbe:
          httpGet: {path: /v1/models/{{ .root.Values.model }}, port: 8080}
          periodSeconds: 5
          failureThreshold: 3
        startupProbe:
          httpGet: {path: /v1/models/{{ .root.Values.model }}, port: 8080}
          periodSeconds: 5
          failureThreshold: 36     # loading the model from MLflow can take a while
        resources:
          requests: {cpu: {{ .root.Values.resources.cpu }}, memory: {{ .root.Values.resources.memory }}}
          limits: {memory: {{ .root.Values.resources.memory }}}
        securityContext:
          allowPrivilegeEscalation: false
          capabilities: {drop: [ALL]}
{{- end }}
