# traffic-oracle Helm chart

Kubernetes deployment of Traffic Oracle: a fetcher that records travel times and
taxi prices on a fixed interval (Prometheus metrics on `/metrics`), Prometheus as
the time-series store, and Grafana with the dashboard pre-provisioned.

## Install

### 1. Push the fetcher image

The fetcher image is built locally by compose, so push it somewhere the cluster
can pull from first:

```sh
docker build -t ghcr.io/you/traffic-oracle-fetcher:0.3.0 .
docker push ghcr.io/you/traffic-oracle-fetcher:0.3.0
```

### 2. Create the secrets

Never put these in a values file: Helm stores rendered values in the release
secret, so anything there is readable with `helm get values` and tends to end up
committed.

The API credentials are loaded with `envFrom`, so the keys must be named exactly
as the fetcher's environment variables. The project README explains how to
obtain each value.

```sh
kubectl create secret generic traffic-oracle-credentials \
  --from-literal=NESHAN_API_KEY=... \
  --from-literal=SNAPP_API_KEY=... \
  --from-literal=SNAPP_API_REFRESH_TOKEN=... \
  --from-literal=TAPSI_API_KEY=...
```

An existing `.env` has the right shape already, if it holds only those four keys:

```sh
kubectl create secret generic traffic-oracle-credentials --from-env-file=.env
```

The Grafana admin login is a second secret, with keys `admin-user` and
`admin-password`:

```sh
kubectl create secret generic traffic-oracle-grafana \
  --from-literal=admin-user=admin \
  --from-literal=admin-password="$(openssl rand -base64 24)"
```

Both are plain Kubernetes Secrets — base64, not encrypted. Enable encryption at
rest, or source them from SOPS / External Secrets / Vault, if this cluster
warrants it.

### 3. Install

Copy `values-example.yaml`, set the image, the two secret names, your routes and
your hostname, and install:

```sh
helm install traffic-oracle ./helm/traffic-oracle -f my-values.yaml
```

Rendering fails with a named error if `fetcher.image`, `credentials.secretName`,
`grafana.adminSecretName`, or `ingress.host` is unset. Secret names are not
resolved against the cluster, so a typo or a missing secret surfaces as a pod
stuck in `CreateContainerConfigError` — check with
`kubectl describe pod -l component=fetcher`.

## Values

| Key | Default | Description |
| --- | --- | --- |
| `timezone` | `Asia/Tehran` | `TZ` for the fetcher and Grafana. |
| `fetcher.image` | `""` | **Required.** Full image reference, tag included — the chart adds no tag, and an untagged reference resolves to `:latest`. |
| `fetcher.metricsUpdateIntervalSeconds` | `60` | `METRICS_UPDATE_INTERVAL_SECONDS` — minimum time between background refreshes that call external APIs; `/metrics` only exposes current gauge values. |
| `prometheus.imageTag` | (set in example) | Prometheus image tag (e.g. `v3.2.1`). |
| `prometheus.retention` | (set in example) | TSDB retention passed to `--storage.tsdb.retention.time`. |
| `credentials.secretName` | `""` | **Required.** Secret with `NESHAN_API_KEY`, `SNAPP_API_KEY`, `SNAPP_API_REFRESH_TOKEN`, `TAPSI_API_KEY`. |
| `origins.pairs` | one placeholder pair | Rendered into `origins.yaml`. |
| `persistence.storageClass` | `""` | Applies to all PVCs; `""` uses the cluster default. |
| `persistence.dataSize` | `1Gi` | Snapp token state and duration history JSON on the fetcher PVC. |
| `persistence.grafanaSize` | `2Gi` | Grafana's database. |
| `persistence.prometheusSize` | `2Gi` | Prometheus TSDB. |
| `grafana.adminSecretName` | `""` | **Required.** Secret with `admin-user` and `admin-password`. |
| `ingress.className` | `""` | IngressClass that should claim the Ingress — which controller serves it (`nginx`, `traefik`, …), nothing to do with Grafana. `""` relies on the class marked default; if none is, nothing routes. `kubectl get ingressclass` lists them. |
| `ingress.host` | `""` | **Required.** Hostname, and the basis of Grafana's root URL. |

Things a chart often parameterizes are template literals here, pinned the way
`docker-compose.yaml` pins them: image tags for Grafana and Prometheus, resource
requests and limits, security contexts, `accessModes: ReadWriteOnce`, the dashboard
landing page, and service ports. Edit the templates to change them.

Three consequences worth knowing:

- **Grafana's root URL follows the Ingress.** `GF_SERVER_ROOT_URL` is derived as
  `http://<ingress.host>`, so it cannot drift out of sync with the way in.
- **A private registry needs a pull secret.** There is no `imagePullSecrets`
  value; add it to the chart's ServiceAccount in
  `templates/serviceaccount.yaml`, which applies to all pods:

  ```yaml
  imagePullSecrets:
    - name: my-registry-secret
  ```

- **NetworkPolicies are always applied.** On a CNI that enforces policy,
  Prometheus may scrape the fetcher and Grafana may query Prometheus; other pods
  cannot reach fetcher metrics or Prometheus by default. Port-forward the Grafana
  service for debugging, or delete the policies while debugging. On a CNI without
  enforcement the policies are ignored.
- **Container log rotation is kubelet-scoped.** Compose caps each service at
  ~100 MiB across 10 files (`max-size: 10m`, `max-file: 10`). On Kubernetes,
  match that on the node (e.g. `containerLogMaxSize: 10Mi`,
  `containerLogMaxFiles: 10`) — the chart cannot set per-pod log limits.

## Grafana config

The chart is the single home for Grafana's configuration, and `docker-compose.yaml`
mounts it from here:

```
files/dashboards/traffic-oracle.json              # the dashboard
files/provisioning/datasources/traffic-data.yaml  # the Prometheus datasource
files/provisioning/dashboards/traffic-oracle.yaml # the dashboard provider
```

Nothing is duplicated or symlinked: the chart reads these with `.Files.Glob`
into three ConfigMaps (all from `templates/grafana-configmaps.yaml`), and
compose bind-mounts the same two directories. Add a
`.json` file to `files/dashboards/`, or a `.yaml` to either provisioning
directory, and both deployments pick it up with no template change.

The Prometheus base URL differs between compose and the chart, so it lives in
the environment instead of the provisioning file:

| | `PROMETHEUS_URL` |
| --- | --- |
| compose | `http://prometheus:9090` |
| chart | `http://<release>-traffic-oracle-prometheus:9090` |

Grafana expands `${VAR}` when it parses provisioning files. Note that Grafana
does not fail when the variable is unset — it provisions an empty URL — so a
hand-rolled `docker run` that omits it gets a silently broken datasource.

Editing the datasource therefore means reading two places: the YAML under
`files/provisioning/datasources/` for structure, and compose or
`templates/grafana-deployment.yaml` for the host.