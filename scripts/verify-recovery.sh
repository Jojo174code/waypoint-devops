#!/usr/bin/env bash
# Self-healing check on the kind cluster: data survives app and Postgres pod
# deletion, the Service keeps answering while one app pod is replaced, and
# /ready reports 503 (with /healthz still 200) while Postgres is down.
# Output is also written to docs/evidence/recovery.txt.
set -euo pipefail

NS=${NS:-waypoint}
URL=${URL:-http://localhost:8080}
SEED_ID=${SEED_ID:-afca6e81}
OUT=${OUT:-docs/evidence/recovery.txt}

mkdir -p "$(dirname "$OUT")"
exec > >(tee "$OUT") 2>&1

poll_log=$(mktemp)
pg_scaled_down=0
cleanup() {
  rm -f -- "$poll_log"
  # Never leave Postgres at 0 replicas, whatever made the script exit.
  if [ "$pg_scaled_down" = 1 ]; then
    echo "cleanup: scaling Postgres back to 1"
    kubectl -n "$NS" scale statefulset/postgres --replicas=1 || true
  fi
}
trap cleanup EXIT

step() { printf '\n== %s (%s)\n' "$1" "$(date -u +%H:%M:%SZ)"; }

wait_ready() {
  for _ in $(seq 60); do
    if curl -fs "$URL/ready" > /dev/null; then return 0; fi
    sleep 2
  done
  echo "FAIL: $URL/ready not 200 after 120s"
  exit 1
}

# HTTP status of a path, requested from inside an app pod (bypasses the Service,
# which has no ready endpoints while Postgres is down).
in_pod_status() {
  kubectl -n "$NS" exec deploy/waypoint -- python -c "
import urllib.error, urllib.request
try:
    print(urllib.request.urlopen('http://127.0.0.1:8080$1', timeout=10).status)
except urllib.error.HTTPError as e:
    print(e.code)
"
}

step "Cluster state"
kubectl -n "$NS" get pods,pvc -o wide
wait_ready

step "Create a project (copy of the seeded demo)"
name="recovery-check-$(date -u +%Y%m%d%H%M%S)"
if ! curl -fsS -o /dev/null "$URL/api/projects/$SEED_ID"; then
  echo "== FAIL: source project $SEED_ID not found (set SEED_ID to an existing project id)"
  exit 1
fi
pid=$(curl -fsS -X POST "$URL/api/projects/$SEED_ID/copy?name=$name" \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["project_id"])')
echo "created project $pid ($name)"

step "Delete one app pod while polling /healthz through the Service"
# ClientIP affinity pins this host to one app pod, so deleting an arbitrary pod
# might never touch the one answering the poller. Send one tagged request, find
# the pod whose access log shows it, and delete that pod.
tag="recovery-$$-$(date -u +%s)"
curl -fsS "$URL/healthz?probe=$tag" > /dev/null
sleep 1
victim=""
for pod in $(kubectl -n "$NS" get pods -l app=waypoint -o jsonpath='{.items[*].metadata.name}'); do
  if kubectl -n "$NS" logs "$pod" --since=2m | grep -q -- "probe=$tag"; then victim=$pod; fi
done
if [ -z "$victim" ]; then
  echo "FAIL: no app pod logged the tagged request"
  exit 1
fi
echo "pod serving this client: $victim"
(
  for _ in $(seq 40); do
    if curl -fs -m 2 "$URL/healthz" > /dev/null; then echo ok; else echo fail; fi
    sleep 0.5
  done
) > "$poll_log" &
poller=$!
sleep 2
kubectl -n "$NS" delete pod "$victim"
wait "$poller"
ok=$(grep -c '^ok$' "$poll_log" || true)
fail=$(grep -c '^fail$' "$poll_log" || true)
echo "deleted $victim; /healthz during replacement: $ok ok, $fail failed"
if [ "$fail" != 0 ]; then
  echo "FAIL: the Service refused or dropped requests while a pod was replaced"
  exit 1
fi
kubectl -n "$NS" rollout status deployment/waypoint --timeout=180s
kubectl -n "$NS" get pods -l app=waypoint

step "Delete the Postgres pod"
kubectl -n "$NS" delete pod postgres-0
kubectl -n "$NS" rollout status statefulset/postgres --timeout=180s
wait_ready
kubectl -n "$NS" get pods -l app=postgres
kubectl -n "$NS" get pvc

step "Project still present after both deletions"
curl -fsS "$URL/api/projects/$pid" > /dev/null
echo "GET /api/projects/$pid: 200"

step "Postgres scaled to 0: /ready 503, /healthz 200 (from inside an app pod)"
pg_scaled_down=1
kubectl -n "$NS" scale statefulset/postgres --replicas=0
kubectl -n "$NS" wait --for=delete pod/postgres-0 --timeout=120s
ready=$(in_pod_status /ready)
health=$(in_pod_status /healthz)
echo "/ready=$ready /healthz=$health"
if [ "$ready" != 503 ] || [ "$health" != 200 ]; then
  echo "FAIL: expected /ready=503 and /healthz=200"
  exit 1
fi

step "Scale Postgres back to 1"
kubectl -n "$NS" scale statefulset/postgres --replicas=1
pg_scaled_down=0
kubectl -n "$NS" rollout status statefulset/postgres --timeout=180s
wait_ready
curl -fsS "$URL/api/projects/$pid" > /dev/null
echo "GET /api/projects/$pid: 200"
kubectl -n "$NS" get pods,pvc

step "PASS"
