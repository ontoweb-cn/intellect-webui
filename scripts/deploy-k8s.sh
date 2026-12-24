#!/usr/bin/env bash
# Intellect WebUI — K8S Deployment Script
#
# Deploys intellect-webui to a Kubernetes cluster in one of two modes:
#
#   --mode shared  → Shared directory mode (PVC shared with intellect-team)
#   --mode sse     → SSE mode (WebUI connects to Gateway via HTTP/SSE)
#
# Usage:
#   ./scripts/deploy-k8s.sh --mode shared                    # deploy shared mode
#   ./scripts/deploy-k8s.sh --mode sse                       # deploy SSE mode
#   ./scripts/deploy-k8s.sh --mode sse --tag v1.0.0          # custom image tag
#   ./scripts/deploy-k8s.sh --mode shared --dry-run          # preview only
#   ./scripts/deploy-k8s.sh --mode sse --delete              # tear down
#
# Prerequisites:
#   - kubectl configured and connected to the target cluster
#   - intellect-team deployed in the same namespace (for SSE mode, Gateway must be running)
#   - Docker image pushed to the registry
set -euo pipefail

# ── Defaults ─────────────────────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
K8S_DIR="$PROJECT_ROOT/deploy/k8s"

NAMESPACE="${NAMESPACE:-intellect}"
TAG="${TAG:-latest}"
DOCKER_REGISTRY="${DOCKER_REGISTRY:-crpi-okdl7kgk1p2exqcm.cn-hangzhou.personal.cr.aliyuncs.com/ontoweb}"
IMAGE_NAME="${IMAGE_NAME:-intellect-webui}"

MODE=""
DRY_RUN=0
DELETE=0
AUTO_YES=0

# ── Parse arguments ──────────────────────────────────────────────────────────
while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode)       MODE="$2"; shift 2 ;;
    --tag)        TAG="$2"; shift 2 ;;
    --namespace)  NAMESPACE="$2"; shift 2 ;;
    --registry)   DOCKER_REGISTRY="$2"; shift 2 ;;
    --dry-run)    DRY_RUN=1; shift ;;
    --delete)     DELETE=1; shift ;;
    --yes|-y)     AUTO_YES=1; shift ;;
    --help|-h)
      cat <<'EOF'
Usage: ./scripts/deploy-k8s.sh --mode <shared|sse> [OPTIONS]

Options:
  --mode MODE       Deployment mode: 'shared' or 'sse' (required)
  --tag TAG         Docker image tag (default: latest)
  --namespace NS    K8S namespace (default: intellect)
  --registry REG    Docker registry prefix
  --dry-run         Print manifests without applying
  --delete          Delete the deployment instead of creating it
  --yes, -y         Skip interactive prompts (for CI/automation)

Deployment Modes:
  shared  — WebUI and intellect-team share a PVC (/opt/data).
            W-4: dialogue uses Gateway remote backend (manual in-process Python retired).
            Both pods must be on the same node (ReadWriteOnce).

  sse     — WebUI connects to intellect-team Gateway via HTTP/SSE.
            No shared filesystem. Independent PVCs.
            Gateway must be running and accessible for both modes.
EOF
      exit 0
      ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

if [ -z "$MODE" ]; then
  echo "ERROR: --mode is required (shared or sse)" >&2
  echo "Usage: $0 --mode <shared|sse>" >&2
  exit 1
fi

if [ "$MODE" != "shared" ] && [ "$MODE" != "sse" ]; then
  echo "ERROR: --mode must be 'shared' or 'sse', got: $MODE" >&2
  exit 1
fi

FULL_IMAGE="${DOCKER_REGISTRY}/${IMAGE_NAME}:${TAG}"

echo "============================================"
echo "  Intellect WebUI — K8S Deployment"
echo "============================================"
echo "  Mode      : ${MODE}"
echo "  Namespace : ${NAMESPACE}"
echo "  Image     : ${FULL_IMAGE}"
echo "  Dry run   : ${DRY_RUN}"
echo "  Delete    : ${DELETE}"
echo "============================================"
echo ""

# ── Pre-flight checks ───────────────────────────────────────────────────────
echo "[preflight] Checking kubectl connection..."
if ! kubectl cluster-info >/dev/null 2>&1; then
  echo "ERROR: kubectl cannot connect to the cluster. Check your kubeconfig." >&2
  exit 1
fi
echo "[preflight] kubectl OK"

echo "[preflight] Checking namespace '${NAMESPACE}'..."
if ! kubectl get namespace "$NAMESPACE" >/dev/null 2>&1; then
  echo "[preflight] Namespace '${NAMESPACE}' not found, creating..."
  kubectl apply -f "$K8S_DIR/namespace.yaml"
fi
echo "[preflight] Namespace OK"

if [ "$MODE" = "sse" ]; then
  echo "[preflight] Checking intellect-team Gateway service..."
  if kubectl get service intellect-gateway -n "$NAMESPACE" >/dev/null 2>&1; then
    echo "[preflight] Gateway service found"
  else
    echo "WARNING: intellect-gateway service not found in namespace '${NAMESPACE}'." >&2
    echo "         SSE mode requires the Gateway to be running." >&2
    if [ "$AUTO_YES" -eq 1 ]; then
      echo "         --yes specified, continuing anyway."
    elif [ -t 0 ]; then
      echo "         Continue anyway? (y/N)"
      read -r answer
      if [ "$answer" != "y" ] && [ "$answer" != "Y" ]; then
        exit 1
      fi
    else
      echo "         Non-interactive shell detected. Aborting. Use --yes to override." >&2
      exit 1
    fi
  fi
fi

# ── Delete mode ──────────────────────────────────────────────────────────────
if [ "$DELETE" -eq 1 ]; then
  echo ""
  echo "[delete] Removing intellect-webui deployment..."
  kubectl delete deployment intellect-webui -n "$NAMESPACE" --ignore-not-found
  kubectl delete service intellect-webui -n "$NAMESPACE" --ignore-not-found
  kubectl delete ingress intellect-webui -n "$NAMESPACE" --ignore-not-found
  # Clean up PVCs for the specified mode
  if [ "$MODE" = "sse" ]; then
    kubectl delete pvc intellect-webui-data -n "$NAMESPACE" --ignore-not-found
  elif [ "$MODE" = "shared" ]; then
    kubectl delete pvc intellect-shared-data -n "$NAMESPACE" --ignore-not-found
    kubectl delete pvc intellect-team-src -n "$NAMESPACE" --ignore-not-found
  fi
  echo "[delete] Done."
  exit 0
fi

# ── Clean up stale resources from the other mode ────────────────────────────
# Both modes use the same Deployment/Service name. When switching modes,
# clean up PVCs that belong to the old mode to avoid orphaned storage.
if [ "$DRY_RUN" -eq 0 ]; then
  if [ "$MODE" = "sse" ]; then
    # Switching to SSE: remove shared-mode PVCs if they exist
    for pvc in intellect-shared-data intellect-team-src; do
      if kubectl get pvc "$pvc" -n "$NAMESPACE" >/dev/null 2>&1; then
        echo "[cleanup] Removing stale shared-mode PVC: $pvc"
        kubectl delete pvc "$pvc" -n "$NAMESPACE" --ignore-not-found
      fi
    done
  elif [ "$MODE" = "shared" ]; then
    # Switching to shared: remove SSE-mode PVC if it exists
    if kubectl get pvc intellect-webui-data -n "$NAMESPACE" >/dev/null 2>&1; then
      echo "[cleanup] Removing stale SSE-mode PVC: intellect-webui-data"
      kubectl delete pvc intellect-webui-data -n "$NAMESPACE" --ignore-not-found
    fi
  fi
fi

# ── Validate secret (SSE mode only) ─────────────────────────────────────────
if [ "$MODE" = "sse" ]; then
  _secret_file="$K8S_DIR/webui-secret.yaml"
  if grep -q 'CHANGE_ME' "$_secret_file" 2>/dev/null; then
    echo "WARNING: $_secret_file contains 'CHANGE_ME' placeholder." >&2
    echo "         The SSE deployment will fail to authenticate to the Gateway." >&2
    echo "         Edit the file and set a real REMOTE_AGENT_TOKEN before deploying." >&2
    if [ "$AUTO_YES" -eq 1 ]; then
      echo "         --yes specified, continuing anyway." >&2
    elif [ -t 0 ]; then
      echo "         Continue anyway? (y/N)"
      read -r answer
      if [ "$answer" != "y" ] && [ "$answer" != "Y" ]; then
        exit 1
      fi
    else
      echo "         Non-interactive shell detected. Aborting. Use --yes to override." >&2
      exit 1
    fi
  fi
fi

# ── Apply manifests ──────────────────────────────────────────────────────────
KUBECTL_CMD="apply"
if [ "$DRY_RUN" -eq 1 ]; then
  KUBECTL_CMD="apply --dry-run=client"
fi

echo ""
echo "[deploy] Applying shared infrastructure..."
kubectl $KUBECTL_CMD -f "$K8S_DIR/webui-configmap.yaml"
kubectl $KUBECTL_CMD -f "$K8S_DIR/webui-secret.yaml"

echo ""
if [ "$MODE" = "shared" ]; then
  echo "[deploy] Applying shared-directory mode manifests..."
  kubectl $KUBECTL_CMD -f "$K8S_DIR/webui-shared-pvc.yaml"
  kubectl $KUBECTL_CMD -f "$K8S_DIR/webui-shared-deployment.yaml"
else
  echo "[deploy] Applying SSE mode manifests..."
  kubectl $KUBECTL_CMD -f "$K8S_DIR/webui-sse-deployment.yaml"
fi

# Optionally apply Ingress (uncomment if needed)
# echo "[deploy] Applying Ingress..."
# kubectl $KUBECTL_CMD -f "$K8S_DIR/webui-ingress.yaml"

if [ "$DRY_RUN" -eq 1 ]; then
  echo ""
  echo "[dry-run] Manifests printed above. No changes applied."
  exit 0
fi

# ── Wait for rollout ────────────────────────────────────────────────────────
echo ""
echo "[deploy] Waiting for deployment rollout..."
kubectl rollout status deployment/intellect-webui -n "$NAMESPACE" --timeout=120s

echo ""
echo "============================================"
echo "  Deployment complete!"
echo "============================================"
echo ""

# ── Show status ──────────────────────────────────────────────────────────────
echo "Pods:"
kubectl get pods -n "$NAMESPACE" -l app=intellect-webui -o wide
echo ""
echo "Services:"
kubectl get svc -n "$NAMESPACE" -l app=intellect-webui
echo ""

# ── Access info ──────────────────────────────────────────────────────────────
WEBUI_POD=$(kubectl get pods -n "$NAMESPACE" -l app=intellect-webui -o jsonpath='{.items[0].metadata.name}' 2>/dev/null || echo "")
if [ -n "$WEBUI_POD" ]; then
  echo "Access WebUI:"
  echo "  # Port-forward:"
  echo "  kubectl port-forward -n ${NAMESPACE} svc/intellect-webui 9119:9119"
  echo "  # Then open: http://localhost:9119"
  echo ""
  echo "  # Check health:"
  echo "  kubectl exec -n ${NAMESPACE} ${WEBUI_POD} -- curl -s http://localhost:9119/health"
  echo ""
  echo "  # View logs:"
  echo "  kubectl logs -n ${NAMESPACE} ${WEBUI_POD} -f"
fi
