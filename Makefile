# Waypoint on a local kind cluster. Typical run: make up deploy verify
CLUSTER ?= devops-final
# Keep this tag equal to images.newTag in k8s/kustomization.yaml (`make lint` checks it).
IMAGE   ?= ghcr.io/jojo174code/waypoint-devops:0.1.0
NS      ?= waypoint

.PHONY: up secrets deploy verify load recover lint test down

up: ## create the kind cluster (localhost:8080 -> NodePort 30080)
	@kind get clusters | grep -qx '$(CLUSTER)' || kind create cluster --name $(CLUSTER) --config kind-config.yaml

secrets: ## create k8s/secrets.env (random DB password) and k8s/ai.env; existing files are kept
	@umask 077; \
	if [ ! -f k8s/secrets.env ]; then \
	  pw=$$(openssl rand -hex 24); \
	  sed "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$$pw/" k8s/secrets.env.example > k8s/secrets.env; \
	  echo "wrote k8s/secrets.env"; \
	fi; \
	if [ ! -f k8s/ai.env ]; then \
	  cp k8s/ai.env.example k8s/ai.env; \
	  echo "wrote k8s/ai.env (add an OpenRouter key to enable AI features)"; \
	fi; \
	chmod 600 k8s/secrets.env k8s/ai.env

deploy: secrets ## apply the manifests and wait for every pod
	kubectl apply -k k8s
	kubectl -n $(NS) rollout status statefulset/postgres --timeout=180s
	kubectl -n $(NS) rollout status deployment/waypoint --timeout=180s

verify: ## probe the app through the NodePort
	curl -fsS localhost:8080/healthz && echo
	curl -fsS localhost:8080/ready && echo
	curl -fsS localhost:8080/api/projects | head -c 300 && echo

load: ## offline fallback: build the image locally and load it into kind
	docker build -t $(IMAGE) .
	kind load docker-image $(IMAGE) --name $(CLUSTER)

recover: ## self-healing check; writes docs/evidence/recovery.txt
	scripts/verify-recovery.sh

lint:
	uv run ruff check .
	hadolint Dockerfile
	shellcheck scripts/*.sh
	actionlint
	@grep -q 'newTag: "$(lastword $(subst :, ,$(IMAGE)))"' k8s/kustomization.yaml \
	  || { echo "IMAGE tag and k8s/kustomization.yaml newTag differ"; exit 1; }

test:
	uv run pytest -ra

down:
	kind delete cluster --name $(CLUSTER)
