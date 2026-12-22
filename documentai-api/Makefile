.PHONY: \
	.env.e2e \
	_require-jq \
	api-key \
	api-key-deactivate \
	api-key-list \
	diagrams \
	format-yaml \
	generate-categories \
	generate-env-names \
	generate-geometry-candidates \
	tenant \
	tenant-deactivate \
	tenant-list \
	build \
	check \
	check-blueprint-schemas \
	check-forms \
	clean \
	clean-volumes \
	env-from-aws \
	format \
	help \
	init \
	init-local \
	lint \
	lint-mypy \
	lint-ruff \
	lint-imports \
	lint-uv \
	lint-yaml \
	login \
	openapi-spec \
	postman \
	pull-blueprint-fields \
	pull-blueprint-schemas \
	pull-forms \
	release-build \
	run-logs \
	setup-env \
	start \
	start-local \
	stop \
	test \
	test-smoke \
	test-e2e \
	test-e2e-routing \
	test-e2e-forms \
	run-extraction-compare-fixtures \
	regen-extraction-compare-summary \
	extraction-compare-charts \
	extraction-compare-pdf \
	test-integration \
	test-regression \
	metrics-agg \
	metrics-agg-last-n-days \
	usage-report \
	usage-report-lambda \
	usage-digest \
	usage-digest-lambda \

.DEFAULT_GOAL := help

# Check that given variables are set and all have non-empty values,
# die with an error otherwise.
#
# Params:
#   1. Variable name(s) to test.
#   2. (optional) Error message to print.
# Based off of https://stackoverflow.com/questions/10858261/how-to-abort-makefile-if-variable-not-set
check_defined = \
	$(strip $(foreach 1,$1, \
        $(call __check_defined,$1,$(strip $(value 2)))))
__check_defined = \
	$(if $(value $1),, \
		$(error Undefined $1$(if $2, ($2))$(if $(value @), \
			required by target '$@')))

_require-jq:
	@command -v jq >/dev/null || (echo "jq required" && exit 1)

_require-tesseract:
	@command -v tesseract >/dev/null || (echo "tesseract binary required: brew install tesseract" && exit 1)
	@tesseract --list-langs 2>/dev/null | grep -q '^spa$$' || (echo "Tesseract Spanish language pack required: brew install tesseract-lang" && exit 1)

define get_api_lambda_env_vars
	FN=$$(aws lambda list-functions --query "Functions[?contains(FunctionName, 'docai') && ends_with(FunctionName, '-api')].FunctionName" --output text); \
	test -n "$$FN" || (echo "No deployed docai *-api Lambda found" && exit 1); \
	aws lambda get-function-configuration --function-name "$$FN" \
	  --query "Environment.Variables" --output json | \
	jq -r 'to_entries[] | "\(.key)=\(.value | @sh)"'
endef

define get_worker_lambda_env_vars
	FN=$$(aws lambda list-functions --query "Functions[?contains(FunctionName, 'docai') && ends_with(FunctionName, '-document-processor')].FunctionName" --output text); \
	test -n "$$FN" || (echo "No deployed docai *-document-processor Lambda found" && exit 1); \
	aws lambda get-function-configuration --function-name "$$FN" \
	  --query "Environment.Variables" --output json | \
	jq -r 'to_entries[] | "\(.key)=\(.value | @sh)"'
endef

# Optional --profile for the aws CLI, from AWS_PROFILE (same convention as the other targets).
AWS_PROFILE_ARG := $(if $(AWS_PROFILE),--profile $(AWS_PROFILE),)

# Name of the deployed docai Lambda whose name ends in -$(1) (shell snippet; sets $$FN).
define find_lambda
	FN=$$(aws lambda list-functions $(AWS_PROFILE_ARG) --query "Functions[?contains(FunctionName, 'docai') && ends_with(FunctionName, '-$(1)')].FunctionName" --output text); \
	test -n "$$FN" && test "$$FN" != "None" || (echo "No deployed docai *-$(1) Lambda found" && exit 1)
endef

# KEY='value' lines for the environment of the deployed Lambda found by find_lambda.
define dump_lambda_env
	aws lambda get-function-configuration $(AWS_PROFILE_ARG) --function-name "$$FN" \
	  --query "Environment.Variables" --output json | \
	jq -r 'to_entries[] | "\(.key)=\(.value | @sh)"'
endef

##################################################
# Constants
##################################################

APP_NAME := documentai-api
APP_DOCS_DIR := $(CURDIR)/../docs/$(APP_NAME)
SPEC_DIR := /docs/documentai-api/spec
TRAILER_DIR := /docs/documentai-api/media/trailer
TF_DIR := ../infra/environments/dev

DIAGRAMS := \
	$(APP_DOCS_DIR)/media/diagrams/architecture.svg \
	$(APP_DOCS_DIR)/media/diagrams/bda-and-ocr-paths.svg \
	$(APP_DOCS_DIR)/media/diagrams/data-model-erd.svg \
	$(APP_DOCS_DIR)/media/diagrams/preclassification.svg \
	$(APP_DOCS_DIR)/media/diagrams/request-lifecycle.svg \
	$(APP_DOCS_DIR)/media/diagrams/textract-paths.svg

# By default, all python/uv commands will run inside of the docker container
# if you wish to run this natively, add RUN_CMD_APPROACH=local to your environment vars
# You can set this by either running `export RUN_CMD_APPROACH=local` in your shell or add
# it to your ~/.zshrc file (and run `source ~/.zshrc`)
ifeq "$(RUN_CMD_APPROACH)" "local"
RUN_CMD :=
else
RUN_CMD := docker compose run $(DOCKER_EXEC_ARGS) --rm $(APP_NAME)
endif

PY_RUN_CMD := $(RUN_CMD) uv run --frozen
AWS_RUN_CMD := uv run --frozen

ifdef CI
FMT_ARGS := --check
LINT_ARGS :=
else
FMT_ARGS :=
LINT_ARGS := --fix
endif

##################################################
# Build & Run
##################################################
setup-env: ## Set up local environment file
	@test -f .env || cp local.env.example .env

build: ## Build Docker containers
	docker compose build

start: ## Start containers in detached mode
	docker compose up --renew-anon-volumes --detach

start-local: ## Run the application server natively
	$(PY_RUN_CMD) documentai_api

run-logs: start ## Start containers and follow logs
	docker compose logs --follow --no-color $(APP_NAME)

init: setup-env ## Initialize project (container-based)
	docker compose build

init-local: setup-env ## Initialize project for native development
	uv sync --all-extras --frozen

sync: ## Update lockfile and sync dependencies
	uv lock && $(RUN_CMD) uv sync --all-extras

clean-volumes: ## Remove project docker volumes
	docker compose down --volumes

stop: ## Stop containers
	docker compose down

check: ## Run all checks
check: format lint test test-audit pip-audit

release-build: ## Build production Docker image
	docker buildx build \
		--platform=linux/amd64 \
		$(OPTS) \
		.

##################################################
# Testing
##################################################

test: ## Run test suite
	$(PY_RUN_CMD) pytest $(args)

test-coverage: ## Run tests with coverage report
	$(PY_RUN_CMD) pytest --cov=src/documentai_api --cov-branch --cov-report=html:.coverage_report --cov-report=term-missing $(args)

# Capped because -n auto spawns one worker per CPU, and on an 11-CPU machine with an 8 GB
# Docker VM several workers crash ("node down: Not properly terminated"). Cause not pinned
# down; likely memory pressure. Override with e.g. `make test-parallel WORKERS=auto`.
WORKERS ?= 4

test-parallel: ## Run test suite in parallel
	$(PY_RUN_CMD) pytest -n $(WORKERS) $(args)

test-audit: ## Run audit logging tests
	$(PY_RUN_CMD) pytest -m "audit" $(args)

pip-audit: ## Run pip-audit dependency vulnerability scan
	$(PY_RUN_CMD) pip-audit --skip-editable

test-integration: ## Run integration tests
	$(PY_RUN_CMD) pytest -m "integration" $(args)

test-smoke: ## Run IAM and worker smoke tests
test-smoke: .env.e2e
	@set -a && . ./.env.e2e && set +a && E2E_WIPE_TENANT=1 uv run --frozen pytest tests/e2e/test_smoke_iam.py tests/e2e/test_smoke_workers.py -m e2e -v $(args)

test-regression: ## Re-run the document-type regression suite against canned BDA results (mocked AWS via moto)
	$(PY_RUN_CMD) pytest -m "regression" $(args)

test-e2e: ## Run e2e tests
test-e2e: .env.e2e
	@set -a && . ./.env.e2e && set +a && uv run --frozen pytest tests/e2e -m "e2e and not e2e_routing" -n 4 $(args)

test-e2e-routing: ## Run e2e routing tests
test-e2e-routing: .env.e2e
	@set -a && . ./.env.e2e && set +a && uv run --frozen pytest tests/e2e -m e2e_routing $(args)

test-e2e-forms: ## Run form e2e tests
test-e2e-forms: .env.e2e
	@set -a && . ./.env.e2e && set +a && E2E_WIPE_TENANT=1 uv run --frozen pytest tests/e2e/test_e2e_standard_form.py -m e2e -n 4 $(args)

run-extraction-compare-fixtures: .env.e2e
run-extraction-compare-fixtures: ## Run BDA vs LLM extraction compare for all fixture documents
	@rm -rf tests/results/extraction_compare/*
	@set -a && . ./.env.e2e && set +a && uv run --frozen run-extraction-compare-fixtures $(args); $(MAKE) extraction-compare-charts

regen-extraction-compare-summary: ## Regenerate per-doc and summary markdown from existing .data.json sidecars
	uv run --frozen python3 -c "from pathlib import Path; from documentai_api.cli.extraction_compare import regen_comparison_md, write_extraction_compare_summary; p = Path('tests/results/extraction_compare'); e = Path('tests/helpers/fixtures/test-documents/happy-path/expected'); regen_comparison_md(p, e); write_extraction_compare_summary(p, e)"
	$(MAKE) extraction-compare-charts

extraction-compare-charts: ## Render extraction compare .vl.json specs to PNG charts
	docker build -q \
		-f tests/e2e/extraction_compare/Dockerfile.altair \
		-t extraction-compare-charts \
		. > /dev/null
	docker run --rm \
		-v $(PWD)/tests/results/extraction_compare/charts:/data \
		extraction-compare-charts

extraction-compare-pdf: ## Render extraction compare results to a single PDF
	docker build -q \
		-f tests/e2e/extraction_compare/Dockerfile.weasyprint \
		-t extraction-compare-pdf \
		. > /dev/null
	docker run --rm \
		-v $(PWD)/tests/results/extraction_compare:/data \
		-v $(PWD)/tests/e2e/extraction_compare/print.css:/render_pdf.css:ro \
		extraction-compare-pdf

generate-geometry-candidates: _require-tesseract ## Generate ground-truth geometry candidates for fixture documents
	$(AWS_RUN_CMD) --extra cli-geo generate-geometry-candidates $(args)

.env.e2e: _require-jq ## Generate .env.e2e from deployed Lambda env vars + API Gateway endpoint
# BASE_URL/AWS_REGION aren't in the Lambda's own env (that's API Gateway infra
# metadata, and the Lambda uses BDA_REGION, not AWS_REGION) - e2e tests need
# both by these exact names (tests/e2e/conftest.py, test_app_documents.py),
# so pull them from terraform output rather than the Lambda env dump.
	@{ \
	  echo "# Auto-generated by 'make .env.e2e' - do not edit by hand"; \
	  echo "BASE_URL=$$(terraform -chdir=$(TF_DIR) output -raw api_endpoint)"; \
	  echo "AWS_REGION=$$(terraform -chdir=$(TF_DIR) output -raw region)"; \
	  echo "LAMBDA_FUNCTION_PREFIX=$$(terraform -chdir=$(TF_DIR) output -raw lambda_function_prefix)"; \
	  $(get_worker_lambda_env_vars); \
	  $(get_api_lambda_env_vars); \
	} > .env.e2e
	@chmod 600 .env.e2e
	@echo "Wrote .env.e2e"

# Resource identifiers a locally-run instance of the API needs to reach real
# dev AWS resources - excludes API_AUTH_ENABLED and the Cognito/SSM/CORS vars
# the deployed Lambda has, since those would flip auth away from the
# API_AUTH_INSECURE_SHARED_KEY (local-dev-key) bypass local dev relies on.
ENV_FROM_AWS_KEEP := ^(BDA_PROJECT_ARN_PREFIX\
|BDA_PROJECT_ID_[A-Z_]+\
|BDA_PROFILE_ARN\
|BDA_REGION\
|TENANTS_TABLE_NAME\
|DOCUMENTAI_DOCUMENT_METADATA_TABLE_NAME\
|DOCUMENTAI_DOCUMENT_METADATA_JOB_ID_INDEX_NAME\
|DOCUMENTAI_INPUT_LOCATION\
|DOCUMENTAI_OUTPUT_LOCATION\
|DOCUMENTAI_PREPROCESSING_LOCATION)=

# Backslash-continued lines join with a space, (e.g. "BDA_PROJECT_ARN_PREFIX |BDA_PROFILE_ARN |..."),;
# this breaks the regex above. Remove blank space to create in the desired regex:
# ^(BDA_PROJECT_ARN_PREFIX|BDA_PROFILE_ARN|...)=
ENV_FROM_AWS_KEEP := $(shell echo '$(ENV_FROM_AWS_KEEP)' | tr -d ' ')

env-from-aws: _require-jq ## Append real dev AWS resource identifiers to .env for live local document processing
# Local docker-compose has no EventBridge/Lambda of its own, but the deployed
# dev environment's S3 -> EventBridge -> Document Processor pipeline reacts to
# any object landing in the real input bucket, regardless of who uploaded it.
# So a document posted to the local API *does* get fully processed, as long as
# .env points at real dev resources instead of the documentai-*-local placeholders.
# BDA_PROJECT_ID_* is only on the document-processor Lambda (the API Lambda's env drops
# it to stay under the 4KB limit), so read both; the API values win on duplicates.
	@test -f .env || (echo ".env not found - run 'make setup-env' first" && exit 1)
	@{ \
	  $(get_worker_lambda_env_vars); \
	  $(get_api_lambda_env_vars); \
	} | grep -E "$(ENV_FROM_AWS_KEEP)" >> .env
	@tail -r .env | awk -F'=' '!seen[$$1]++' | tail -r > .env.clean && mv .env.clean .env
	@echo "Appended real dev AWS resource identifiers to .env"

##################################################
# Lint / Format
##################################################

format: ## Format code
	$(PY_RUN_CMD) ruff format $(FMT_ARGS) . $(SPEC_DIR) $(TRAILER_DIR)

format-yaml: ## Format YAML spec files with prettier (requires node/npx)
	npx prettier --write src/documentai_api/forms/

lint: ## Run all linters
lint: lint-ruff lint-uv lint-mypy lint-imports lint-yaml

lint-ruff: ## Lint Python code with ruff
	$(PY_RUN_CMD) ruff check $(LINT_ARGS) . $(SPEC_DIR) $(TRAILER_DIR)

lint-mypy: ## Type check with mypy
	$(PY_RUN_CMD) mypy src tests $(SPEC_DIR)

lint-imports: ## Check import layer boundaries
	$(PY_RUN_CMD) lint-imports --no-logo

lint-uv: ## Check uv lockfile is up-to-date
	$(RUN_CMD) uv lock --check

lint-yaml: ## Lint YAML files
	$(PY_RUN_CMD) yamllint src/documentai_api/forms/

##################################################
# Miscellaneous Utilities
##################################################

login: start ## Start shell in running container
	docker exec -it $(APP_NAME) bash

clean: ## Clean build artifacts
	rm -rf .pytest_cache .coverage_report .coverage __pycache__
	find . -type d -name "__pycache__" -exec rm -rf {} +

api-key: ## Mint an API key (NAME=client ENVIRONMENT=dev TENANT=tenant-id [EXPIRES=ISO8601]).
# Runs natively (not in container) - needs host AWS credentials for DynamoDB.
# Example usage:
#   make api-key NAME=my-client ENVIRONMENT=dev TENANT=my-tenant
#   make api-key NAME=my-client ENVIRONMENT=dev TENANT=my-tenant EXPIRES=2026-12-31T23:59:59Z
	@:$(call check_defined, NAME, client name, e.g. NAME=my-client)
	@:$(call check_defined, ENVIRONMENT, environment, e.g. ENVIRONMENT=dev)
	@:$(call check_defined, TENANT, tenant ID, e.g. TENANT=my-tenant)
	$(AWS_RUN_CMD) api-keys generate --api-key-name "$(NAME)" --environment "$(ENVIRONMENT)" --tenant-id "$(TENANT)" $(if $(EXPIRES),--expires-at "$(EXPIRES)",)

api-key-list: ## List API keys ([NAME=client] [INCLUDE_INACTIVE=1]).
	$(AWS_RUN_CMD) api-keys list $(if $(NAME),--api-key-name "$(NAME)",) $(if $(INCLUDE_INACTIVE),--include-inactive,)

api-key-deactivate: ## Deactivate API key(s) (NAME=client [API_KEY=key] [ALL=1]).
	@:$(call check_defined, NAME, client name, e.g. NAME=my-client)
	$(AWS_RUN_CMD) api-keys deactivate --api-key-name "$(NAME)" $(if $(API_KEY),--api-key "$(API_KEY)",) $(if $(ALL),--all,)

tenant: ## Create a tenant (TENANT=tenant-id DISPLAY_NAME="name" [CONTACT=email] [CONFIDENCE_FLOOR=0.8]).
# Runs natively (not in container) - needs host AWS credentials for DynamoDB.
# Example usage:
#   make tenant TENANT=my-tenant DISPLAY_NAME="My Tenant"
	@:$(call check_defined, TENANT, tenant ID, e.g. TENANT=my-tenant)
	@:$(call check_defined, DISPLAY_NAME, display name, e.g. DISPLAY_NAME="My Tenant")
	$(AWS_RUN_CMD) tenants create --tenant-id "$(TENANT)" --display-name "$(DISPLAY_NAME)" $(if $(CONTACT),--primary-contact "$(CONTACT)",) $(if $(CONFIDENCE_FLOOR),--extraction-confidence-floor "$(CONFIDENCE_FLOOR)",)

tenant-list: ## List tenants ([INCLUDE_INACTIVE=1]).
	$(AWS_RUN_CMD) tenants list $(if $(INCLUDE_INACTIVE),--include-inactive,)

tenant-deactivate: ## Deactivate a tenant (TENANT=tenant-id).
	@:$(call check_defined, TENANT, tenant ID, e.g. TENANT=my-tenant)
	$(AWS_RUN_CMD) tenants deactivate --tenant-id "$(TENANT)"

patch-extraction: ## Rerun extraction locally and patch geometry in S3 (JOB_ID=<jobId> required; add VALUES=1 to also patch values and scores, dev only; APPLY=1 to write, YES=1 to skip confirmation)
	@:$(call check_defined, JOB_ID, document job ID, e.g. JOB_ID=abc-123)
	$(AWS_RUN_CMD) patch-extraction $(if $(VALUES),--values,) $(if $(APPLY),--apply,) $(if $(YES),--yes,) $(if $(AWS_PROFILE),--profile "$(AWS_PROFILE)",) "$(JOB_ID)"

pull-blueprint-fields: ## Write blueprint field labels (ARN=project-arn required)
	@:$(call check_defined, ARN, BDA project ARN, e.g. ARN=arn:aws:bedrock:us-east-1:123:data-automation-project/abc)
	$(AWS_RUN_CMD) pull-blueprint-fields --project-arn "$(ARN)"

pull-blueprint-schemas: ## Preload BDA blueprint schemas into the static schemas file get_all_schemas() reads
	@test -f .env || (echo ".env not found - run 'make setup-env' and 'make env-from-aws' first" && exit 1)
	@set -a && . ./.env && set +a && $(AWS_RUN_CMD) pull-blueprint-schemas write

pull-forms: ## Write forms_generated.json (committed; regenerate whenever spec.yaml files change)
	$(AWS_RUN_CMD) pull-blueprint-schemas pull-forms

check-blueprint-schemas: ## Verify blueprint_schemas.json matches infra/document-types/ and accounts for standard forms
	$(AWS_RUN_CMD) pull-blueprint-schemas check

check-forms: ## Verify forms_generated.json is in sync with the production form specs
	$(AWS_RUN_CMD) pull-blueprint-schemas check-forms

generate-categories: ## Regenerate the PreclassificationCategory enum from infra/document-types/ folder names
	$(AWS_RUN_CMD) generate-categories

generate-env-names: ## Regenerate the EnvVarNames enum from EnvConfig/AppConfig model fields
	$(AWS_RUN_CMD) generate-env-names

metrics-agg: ## Aggregate metrics for a date or range (DATE=YYYY-MM-DD [END=YYYY-MM-DD] [OVERWRITE=1])
	@:$(call check_defined, DATE, target date, e.g. DATE=2025-01-15)
	$(if $(END), \
		$(AWS_RUN_CMD) metrics_aggregator backfill "$(DATE)" "$(END)" $(if $(OVERWRITE),--overwrite,), \
		$(AWS_RUN_CMD) metrics_aggregator cli "$(DATE)" $(if $(OVERWRITE),--overwrite,))

metrics-agg-last-n-days: ## Aggregate metrics for the last N days (DAYS=7 [OVERWRITE=1])
	@:$(call check_defined, DAYS, number of days, e.g. DAYS=7)
	$(AWS_RUN_CMD) metrics_aggregator backfill \
		"$(shell date -v-$(DAYS)d +%Y-%m-%d)" \
		"$(shell date +%Y-%m-%d)" \
		$(if $(OVERWRITE),--overwrite,)

usage-report: _require-jq ## Generate tenant usage report locally (MONTH=current|previous|YYYY-MM); config is read from the deployed Lambda
	@:$(call check_defined, MONTH, target month, e.g. MONTH=2026-01)
# The metrics bucket, Glue database/table and Athena workgroup are read from the deployed
# usage-report Lambda's own environment, so nothing needs to be exported first.
	@$(call find_lambda,usage-report); \
	set -a; eval "$$($(dump_lambda_env))"; set +a; \
	$(AWS_RUN_CMD) usage_report "$(MONTH)"

usage-report-lambda: _require-jq ## Invoke the deployed usage-report Lambda (MONTH=current|previous|YYYY-MM, default current)
	@$(call find_lambda,usage-report); \
	MONTH_ARG="$(or $(MONTH),current)"; \
	OUT=$$(mktemp); \
	echo "Invoking $$FN for $$MONTH_ARG ..."; \
	ERR=$$(aws lambda invoke $(AWS_PROFILE_ARG) --function-name "$$FN" \
	  --payload "{\"month\":\"$$MONTH_ARG\"}" --cli-binary-format raw-in-base64-out \
	  --cli-read-timeout 330 --query FunctionError --output text "$$OUT"); \
	jq . "$$OUT"; rm -f "$$OUT"; \
	test "$$ERR" = "None" || (echo "Lambda returned an error ($$ERR)" && exit 1)

usage-digest: _require-jq ## Send yesterday's usage digest locally now, even if already sent ([DATE=YYYY-MM-DD] for another UTC day, [RESPECT_SCHEDULE=1] to send only if due, [TO=you@example.com [FREQUENCY=daily|weekly|monthly]] to test-send to one address); config is read from the deployed Lambda
# Emails the deployed environment's real digest recipient list, unless TO is set.
	@$(call find_lambda,usage-digest); \
	set -a; eval "$$($(dump_lambda_env))"; set +a; \
	$(AWS_RUN_CMD) usage_digest $(if $(RESPECT_SCHEDULE),--respect-schedule,) $(if $(DATE),--date "$(DATE)",) $(if $(FREQUENCY),--frequency "$(FREQUENCY)",) $(if $(TO),--to "$(TO)",)

usage-digest-lambda: _require-jq ## Invoke the deployed usage-digest Lambda; sends yesterday now ([DATE=YYYY-MM-DD] for another UTC day, [RESPECT_SCHEDULE=1] to send only if due, [TO=existing-recipient@example.com [FREQUENCY=daily|weekly|monthly]] to test-send to one recipient)
	@$(call find_lambda,usage-digest); \
	OUT=$$(mktemp); \
	PAYLOAD=$$(jq -cn --arg force "$(if $(RESPECT_SCHEDULE),false,true)" --arg date "$(DATE)" \
	  --arg frequency "$(FREQUENCY)" --arg to "$(TO)" \
	  '{force: $$force} + (if $$date == "" then {} else {date: $$date} end) \
	    + (if $$frequency == "" then {} else {frequency: $$frequency} end) \
	    + (if $$to == "" then {} else {to: $$to} end)'); \
	echo "Invoking $$FN with $$PAYLOAD ..."; \
	ERR=$$(aws lambda invoke $(AWS_PROFILE_ARG) --function-name "$$FN" \
	  --payload "$$PAYLOAD" --cli-binary-format raw-in-base64-out \
	  --cli-read-timeout 330 --query FunctionError --output text "$$OUT"); \
	jq . "$$OUT"; rm -f "$$OUT"; \
	test "$$ERR" = "None" || (echo "Lambda returned an error ($$ERR)" && exit 1)

openapi-spec: ## Export openapi spec to docs directory and regenerate Postman collection and API tree diagram
	@echo "==> Exporting OpenAPI spec"
	@$(PY_RUN_CMD) export-openapi > $(APP_DOCS_DIR)/spec/openapi.json
	@printf '\033[32m%s\033[0m\n' "Wrote docs/$(APP_NAME)/spec/openapi.json"
	@echo "==> Rendering API tree diagram"
	@python3 $(APP_DOCS_DIR)/spec/generate_api_tree.py > $(APP_DOCS_DIR)/media/diagrams/api-tree.svg
	@printf '\033[32m%s\033[0m\n' "Wrote docs/$(APP_NAME)/media/diagrams/api-tree.svg"
	@echo "==> Regenerating Postman collection"
	@out=$$($(MAKE) --no-print-directory postman 2>&1) || { echo "$$out"; exit 1; }
	@printf '\033[32m%s\033[0m\n' "Wrote docs/$(APP_NAME)/spec/DocumentAI.postman_collection.json"

postman: ## Regenerate the Postman collection from openapi.json
	$(APP_DOCS_DIR)/spec/build.sh

diagrams: ## Render all .mmd diagrams to SVG
diagrams: $(DIAGRAMS)

aws-icon-pack: ## Rebuild docs/documentai-api/icons/aws/icons.json from AWS icon zip (usage: make aws-icon-pack ZIP=/path/to/aws-icons.zip)
	$(if $(ZIP),,$(error ZIP=/path/to/aws-icons.zip required))
	$(AWS_RUN_CMD) build-aws-icon-pack $(ZIP) $(APP_DOCS_DIR)/icons/aws/icons.json

$(APP_DOCS_DIR)/media/diagrams/%.svg: $(APP_DOCS_DIR)/diagrams/%.mmd $(APP_DOCS_DIR)/icons/aws/icons.json $(CURDIR)/Dockerfile.mermaid
	docker build -q -t documentai-mermaid - < $(CURDIR)/Dockerfile.mermaid > /dev/null
	docker run --rm \
	-v $(APP_DOCS_DIR):/data \
	documentai-mermaid \
	-i diagrams/$*.mmd \
	-o media/diagrams/$*.svg \
	$(if $(wildcard $(APP_DOCS_DIR)/diagrams/$*.css),--cssFile diagrams/$*.css) \
	--iconPacks '@iconify-json/material-symbols' \
	--iconPacks '/data/icons/aws'

help: ## Show help
	@grep -Eh '^[a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'
	@echo ""
	@echo "APP_NAME=$(APP_NAME)"
