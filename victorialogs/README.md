# VictoriaLogs (Local Log Hub)

Centralized log store for `kind` pod `stdout` logs and Grafana (`http://localhost:3001`).

## Start

```bash
podman network create otel-hub 2>/dev/null || true
cp .env.example .env
podman compose up -d
```

UI / API: `http://localhost:9428/select/vmui/`

## Attach to a `kind` cluster

```bash
podman network connect kind victorialogs
VLOGS_IP=$(podman inspect victorialogs --format '{{.NetworkSettings.Networks.kind.IPAddress}}')
echo "VictoriaLogs IP on kind: $VLOGS_IP"
```

Ship `/var/log/pods/.../*.log` from `kind` using a `hostNetwork: true` Fluent Bit DaemonSet pointing to `http://${VLOGS_IP}:9428/insert/jsonline?_stream_fields=namespace,pod_name,container&_msg_field=log&_time_field=time`.

## Example LogsQL (KEDA `0 -> 1 -> N`)

```logsql
namespace:ringisho-keda pod_name:~"ai-service-.*" | stats by (_time:10s) count_uniq(pod_name) as active_pods
```

```logsql
namespace:ringisho-keda pod_name:~"ai-service-.*" | stats by (_time:10s, pod_name) count()
```
