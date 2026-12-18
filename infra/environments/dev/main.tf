terraform {
  required_version = ">= 1.10.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.81.0, < 6.75.1"
    }
    awscc = {
      source  = "hashicorp/awscc"
      version = ">= 1.63.0"
    }
  }

  backend "s3" {
    encrypt = true
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = {
      project     = var.project_name
      environment = var.environment
      managed_by  = "terraform"
    }
  }
}

provider "aws" {
  alias  = "bda"
  region = var.bda_region
}

provider "awscc" {
  alias  = "bda"
  region = var.bda_region
}

data "aws_caller_identity" "current" {}

# Bootstrap parameter - create once manually before first plan:
#   aws ssm put-parameter 
#     --name /<project_name>/<environment>/ses-sender-domain \
#     --value "example.com" 
#--type String
data "aws_ssm_parameter" "ses_sender_domain" {
  name = "${local.ssm_prefix}/ses-sender-domain"
}

locals {
  account_id        = data.aws_caller_identity.current.account_id
  ses_sender_domain = trimspace(data.aws_ssm_parameter.ses_sender_domain.value)
  service_name      = "${var.project_name}-${var.environment}-${local.account_id}"

  # SSM
  ssm_prefix = "/${var.project_name}/${var.environment}"

  # S3 path prefixes - single source of truth for env vars + lifecycle rules
  input_prefix       = "input"
  demo_input_prefix  = "${local.input_prefix}/demo"
  output_prefix      = "processed"
  demo_output_prefix = "${local.output_prefix}/demo-"

  # App defaults
  max_bda_invoke_retry_attempts = "3"
  api_auth_enabled              = "true"
  api_auth_cache_ttl            = "300"
  ses_enabled                   = "true"

  worker_timeout_seconds = 300
  # AWS recommends visibility timeout >= 6× the function timeout for SQS event sources.
  sqs_visibility_timeout_seconds = 6 * local.worker_timeout_seconds

  # DynamoDB GSI names - single source of truth for infra + env vars
  gsi_job_id                = "JobIdIndex"
  gsi_external_document_id  = "ExternalDocumentIdIndex"
  gsi_bda_invocation_id     = "BdaInvocationIdIndex"
  gsi_tenant_id             = "TenantIdIndex"
  gsi_status_created_at     = "StatusCreatedAtIndex"
  gsi_batch_id              = "BatchIdIndex"
  gsi_tenant_batches        = "TenantIndex"
  gsi_tenant_builds         = "TenantIndex"
  gsi_external_ref_id       = "ExternalReferenceIdIndex"
  gsi_api_keys_tenant_index = "TenantApiKeyNameIndex"
}

# --- SNS topic for Textract async job completion ---

resource "aws_sns_topic" "textract_form_completion" {
  name = "${local.service_name}-textract-form-completion"
}

resource "aws_sns_topic_policy" "textract_form_completion" {
  arn = aws_sns_topic.textract_form_completion.arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AllowAccountOwner"
        Effect    = "Allow"
        Principal = { AWS = "*" }
        Action    = ["SNS:Publish", "SNS:Subscribe", "SNS:GetTopicAttributes"]
        Resource  = aws_sns_topic.textract_form_completion.arn
        Condition = { StringEquals = { "AWS:SourceOwner" = local.account_id } }
      },
      {
        Sid       = "AllowTextract"
        Effect    = "Allow"
        Principal = { Service = "textract.amazonaws.com" }
        Action    = "SNS:Publish"
        Resource  = aws_sns_topic.textract_form_completion.arn
      }
    ]
  })
}

# IAM role that Textract assumes to publish to the SNS topic.
data "aws_iam_policy_document" "textract_assume_role" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["textract.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "textract_sns" {
  name               = "${local.service_name}-textract-sns"
  assume_role_policy = data.aws_iam_policy_document.textract_assume_role.json
}

resource "aws_iam_role_policy" "textract_sns_publish" {
  name = "sns-publish"
  role = aws_iam_role.textract_sns.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "sns:Publish"
      Resource = aws_sns_topic.textract_form_completion.arn
    }]
  })
}

# --- ECR ---

module "ecr" {
  source = "../../modules/container-image-repository"
  name   = "${var.project_name}-${var.environment}"
}

# --- Storage ---

module "input_bucket" {
  source                         = "../../modules/storage"
  name                           = "${local.service_name}-dde-input"
  service_principals_with_access = ["bedrock.amazonaws.com"]
  cors_allowed_origins           = local.cors_allowed_origins

  lifecycle_rules = [
    {
      id              = "expire-processed"
      prefix          = "${local.input_prefix}/"
      expiration_days = 30
    },
    {
      id              = "expire-demo-uploads"
      prefix          = "${local.demo_input_prefix}/"
      expiration_days = 30
    },
    {
      id              = "expire-preprocessing-originals"
      prefix          = "preprocessing/"
      expiration_days = 30
    },
    {
      id              = "expire-test-runner"
      prefix          = "test-runner/"
      expiration_days = 30
    },
  ]
}

module "output_bucket" {
  source                         = "../../modules/storage"
  name                           = "${local.service_name}-dde-output"
  service_principals_with_access = ["bedrock.amazonaws.com"]

  lifecycle_rules = [{
    id              = "expire-results"
    expiration_days = 30
    },
    {
      id              = "expire-demo-results"
      prefix          = "${local.demo_output_prefix}"
      expiration_days = 30
  }]
}

# --- GuardDuty S3 Malware Protection ---

module "guardduty" {
  count  = var.guardduty_enabled ? 1 : 0
  source = "../../modules/guardduty"

  name_prefix   = local.service_name
  bucket_name   = module.input_bucket.bucket_name
  bucket_arn    = module.input_bucket.bucket_arn
  region        = var.region
  scan_prefixes = ["${local.input_prefix}/", "preprocessing/"]
  kms_key_arn   = data.aws_kms_alias.s3.target_key_arn

  malware_processor_lambda_arn = module.workers["malware-processor"].function_arn

  create_detector      = var.guardduty_create_detector
  existing_detector_id = var.guardduty_existing_detector_id
}

# --- DynamoDB ---

module "email_notification_recipients" {
  source     = "../../modules/nosql"
  table_name = "${local.service_name}-email-notification-recipients"
  hash_key   = "id"

  global_secondary_indexes = [
    {
      name          = "EmailIndex"
      hash_key      = "email"
      hash_key_type = "S"
    },
  ]
}

module "document_metadata" {
  source        = "../../modules/nosql"
  table_name    = "${local.service_name}-document-metadata"
  hash_key      = "fileName"
  ttl_attribute = "ttl"

  global_secondary_indexes = [
    {
      name          = local.gsi_job_id
      hash_key      = "jobId"
      hash_key_type = "S"
    },
    {
      name          = local.gsi_external_document_id
      hash_key      = "externalDocumentId"
      hash_key_type = "S"
    },
    {
      name          = local.gsi_bda_invocation_id
      hash_key      = "bdaInvocationId"
      hash_key_type = "S"
    },
    {
      name          = local.gsi_tenant_id
      hash_key      = "tenantId"
      hash_key_type = "S"
      sort_key      = "createdAt"
      sort_key_type = "S"
    },
    {
      name          = local.gsi_status_created_at
      hash_key      = "processStatus"
      hash_key_type = "S"
      sort_key      = "createdAt"
      sort_key_type = "S"
    },
    {
      name          = local.gsi_batch_id
      hash_key      = "batchId"
      hash_key_type = "S"
    },
  ]
}

module "api_keys" {
  source     = "../../modules/nosql"
  table_name = "${local.service_name}-api-keys"
  hash_key   = "keyHash"

  global_secondary_indexes = [
    {
      name          = local.gsi_api_keys_tenant_index
      hash_key      = "tenantId"
      hash_key_type = "S"
      sort_key      = "apiKeyName"
      sort_key_type = "S"
    },
  ]
}


module "tenants" {
  source     = "../../modules/nosql"
  table_name = "${local.service_name}-tenants"
  hash_key   = "tenantId"
}

module "tenant_request_counts" {
  source        = "../../modules/nosql"
  table_name    = "${local.service_name}-tenant-request-counts"
  hash_key      = "tenantId"
  sort_key      = "date"
  ttl_attribute = "ttl"
}

module "audit_events" {
  source        = "../../modules/nosql"
  table_name    = "${local.service_name}-audit-events"
  hash_key      = "tenantId"
  sort_key      = "timestamp#eventId"
  ttl_attribute = "ttl"

  global_secondary_indexes = [
    {
      name          = "action-timestamp-index"
      hash_key      = "action"
      hash_key_type = "S"
      sort_key      = "timestamp#eventId"
      sort_key_type = "S"
    },
    {
      name          = "actor-email-timestamp-index"
      hash_key      = "actorEmail"
      hash_key_type = "S"
      sort_key      = "timestamp#eventId"
      sort_key_type = "S"
    },
  ]
}
module "extraction_rules" {
  source     = "../../modules/nosql"
  table_name = "${local.service_name}-extraction-rules"
  hash_key   = "tenantId"
  sort_key   = "documentType"
}

module "document_categories" {
  source     = "../../modules/nosql"
  table_name = "${local.service_name}-document-categories"
  hash_key   = "tenantId"
  sort_key   = "categoryName"
}

module "document_batches" {
  source        = "../../modules/nosql"
  table_name    = "${local.service_name}-document-batches"
  hash_key      = "batchId"
  ttl_attribute = "ttl"

  global_secondary_indexes = [
    {
      name          = local.gsi_status_created_at
      hash_key      = "batchStatus"
      hash_key_type = "S"
      sort_key      = "createdAt"
      sort_key_type = "S"
    },
    {
      name          = local.gsi_tenant_batches
      hash_key      = "tenantId"
      hash_key_type = "S"
      sort_key      = "createdAt"
      sort_key_type = "S"
    },
  ]
}

module "document_builds" {
  source        = "../../modules/nosql"
  table_name    = "${local.service_name}-document-builds"
  hash_key      = "buildId"
  sort_key      = "pageNumber"
  sort_key_type = "N"
  ttl_attribute = "ttl"

  global_secondary_indexes = [
    {
      name          = local.gsi_tenant_builds
      hash_key      = "tenantId"
      hash_key_type = "S"
      sort_key      = "createdAt"
      sort_key_type = "S"
    },
    {
      name          = local.gsi_external_ref_id
      hash_key      = "externalReferenceId"
      hash_key_type = "S"
    },
  ]
}

# --- SQS (Metrics Pipeline) ---

module "metrics_queue" {
  source                     = "../../modules/queue"
  name                       = "${local.service_name}-metrics"
  visibility_timeout_seconds = local.sqs_visibility_timeout_seconds
}

module "ocr_mapping_queue" {
  source                     = "../../modules/queue"
  name                       = "${local.service_name}-ocr-mapping"
  visibility_timeout_seconds = local.sqs_visibility_timeout_seconds
}

# --- Analytics (Athena + Glue) ---

module "metrics_bucket" {
  source = "../../modules/storage"
  name   = "${local.service_name}-metrics"

  lifecycle_rules = [
    {
      id                    = "expire-raw-metrics"
      prefix                = "raw/"
      transition_to_ia_days = 30
      expiration_days       = 365
    },
    {
      id                    = "archive-aggregated"
      prefix                = "aggregated/"
      transition_to_ia_days = 90
    },
    {
      id                    = "archive-usage-reports"
      prefix                = "usage-report/"
      transition_to_ia_days = 30
    },
  ]
}

module "analytics" {
  source              = "../../modules/analytics"
  name                = "${local.service_name}-analytics"
  results_bucket_name = "${local.service_name}-athena-results"
  metrics_bucket_name = module.metrics_bucket.bucket_name
}

# --- Config (SSM Parameters) ---

module "config" {
  source = "../../modules/config"
  prefix = local.ssm_prefix

  parameters = {
    "feature-flags/preclassification-based-routing"             = "true"
    "feature-flags/skip-bda-if-unclassified"                    = "false"
    "feature-flags/enable-preclassification-blueprint-matching" = "true"
    "feature-flags/document-crop"                               = "true"
    "feature-flags/textract-identity-enabled"                   = "true"
    "feature-flags/enable-blur-detection"                       = "true"
    "feature-flags/enforce-blur-rejection"                      = "true"
    "feature-flags/include-missing-geo-with-missing-fields"     = "true"
    "feature-flags/flag-multiple-documents-in-multipage"        = "true"
    "feature-flags/ocr-mapping-enabled"                         = "false"
    # Thresholds
    # Vision model ids - swappable at runtime via SSM (no redeploy). Kept as
    # separate params so preclassification and bbox detection can be tuned apart.
    #   Lite  - vision tasks (preclassification, blueprint match: model sees the image)
    #   Pro   - blur empty-quadrant check (spatial reasoning over image crops)
    #   Micro - supplemental extraction: text-only field matching over Textract WORD
    #           blocks (no image sent), cheapest/fastest for basic text-in/text-out
    "models/classification-model-id"          = "us.amazon.nova-pro-v1:0"
    "models/bounding-box-model-id"            = "us.amazon.nova-lite-v1:0"
    "models/blur-quadrant-model-id"           = "us.amazon.nova-pro-v1:0"
    "models/supplemental-extraction-model-id" = "us.amazon.nova-micro-v1:0"
    # OCR mapping reads this path directly (documentai_api.utils.ssm.get_ocr_mapping_model_id),
    # not via a *_MODEL_ID_PARAM env var like the models/* entries above.
    # Pro required - see docs/decisions/2026-09-29-ocr-mapping-model-selection.md:
    # Lite was tested and dropped aggregate accuracy from 82% to 74% (Equivalent Match).
    "ocr-mapping/model-id" = "us.amazon.nova-pro-v1:0"
  }

  allowed_patterns = {
    "feature-flags/preclassification-based-routing"             = "^(true|false)$"
    "feature-flags/skip-bda-if-unclassified"                    = "^(true|false)$"
    "feature-flags/enable-preclassification-blueprint-matching" = "^(true|false)$"
    "feature-flags/document-crop"                               = "^(true|false)$"
    "feature-flags/textract-identity-enabled"                   = "^(true|false)$"
    "feature-flags/enable-blur-detection"                       = "^(true|false)$"
    "feature-flags/enforce-blur-rejection"                      = "^(true|false)$"
    "feature-flags/include-missing-geo-with-missing-fields"     = "^(true|false)$"
    "feature-flags/flag-multiple-documents-in-multipage"        = "^(true|false)$"
    "feature-flags/ocr-mapping-enabled"                         = "^(true|false)$"
  }
}

# --- Cognito Post-Confirmation Worker ---

module "cognito_post_confirmation" {
  source = "../../modules/worker"

  function_name = "${local.service_name}-cognito-post-confirmation"
  description   = "Cognito post-confirmation trigger: sends access request emails via SES"
  image_uri     = local.lambda_image_uri
  command       = ["documentai_api.jobs.cognito_post_confirmation.handler.handler"]
  timeout       = 10
  memory_size   = 1024

  environment_variables = {
    SES_ENABLED                              = local.ses_enabled
    SES_SENDER                               = "noreply@${local.ses_sender_domain}"
    APP_BASE_URL                             = module.admin_ui.url
    EMAIL_NOTIFICATION_RECIPIENTS_TABLE_NAME = module.email_notification_recipients.table_name
    OTEL_SDK_DISABLED                        = "true"
  }

  policy_arns = {
    trigger = aws_iam_policy.cognito_post_confirmation.arn
  }
}

# --- Identity Provider (Cognito) ---

module "admin_ui" {
  source      = "../../modules/static-site"
  name        = "${local.service_name}-admin-ui"
  description = "DocumentAI Admin Console (${var.environment})"
}

module "demo_ui" {
  source      = "../../modules/static-site"
  name        = "${local.service_name}-demo-ui"
  description = "DocumentAI Demo (${var.environment})"
}

module "identity_provider" {
  source = "../../modules/identity-provider"
  name   = "${local.service_name}-console"

  callback_urls = [
    "http://localhost:3000/callback",
    "http://localhost:3001/callback",
    "https://${module.admin_ui.distribution_domain}/callback",
    "https://${module.demo_ui.distribution_domain}/callback",
  ]
  logout_urls = [
    "http://localhost:3000",
    "http://localhost:3001",
    "https://${module.admin_ui.distribution_domain}",
    "https://${module.demo_ui.distribution_domain}",
  ]

  # Google SSO: credentials stored in SSM SecureString parameters (created
  # manually via console/CLI, never committed to the repo). Set to null to
  # disable Google sign-in.
  google_client_id_ssm_param     = var.google_sso_enabled ? "/${var.project_name}/${var.environment}/google-oauth-client-id" : null
  google_client_secret_ssm_param = var.google_sso_enabled ? "/${var.project_name}/${var.environment}/google-oauth-client-secret" : null
  google_allowed_domains         = var.google_allowed_domains

  post_confirmation_enabled     = local.ses_enabled == "true"
  post_confirmation_lambda_arn  = module.cognito_post_confirmation.function_arn
  post_confirmation_lambda_name = module.cognito_post_confirmation.function_name

  otp_enabled          = var.otp_enabled
  otp_ses_sender       = "noreply@${local.ses_sender_domain}"
  otp_ses_region       = var.region
  otp_ses_identity_arn = "arn:aws:ses:${var.region}:${local.account_id}:identity/${local.ses_sender_domain}"
}

# --- Secrets ---

module "secrets" {
  source = "../../modules/secrets"

  secrets = {
    API_AUTH_INSECURE_SHARED_KEY = {
      manage_method     = "generated"
      secret_store_name = "/${var.project_name}/${var.environment}/api-auth-insecure-shared-key"
    }
  }
}

# --- Bedrock Data Automation (one project per parent category) ---
#
# infra/document-types/ is organized into parent categories (identity,
# expenses, assets, income, supporting_records) so that a single BDA project
# per parent category stays under AWS's 40-blueprint-per-project limit as new
# document types are added. Some parent folders contain blueprints directly
# (e.g. identity/*.json); others group several leaf folders underneath them
# (e.g. income/employer_income/*.json, income/dependent_income/*.json) -
# json_paths walks both shapes recursively so either is supported.
locals {
  blueprint_path = "${path.module}/../../document-types"
  json_paths     = fileset(local.blueprint_path, "**/*.json")

  blueprint_list = [
    for filepath in local.json_paths : {
      path  = filepath
      parts = split("/", filepath)
    }
  ]

  # Leaf folders: the directory immediately containing a managed_blueprints.json.
  # Flat categories (e.g. "identity") are their own leaf; nested categories
  # (e.g. "income/employer_income") are one leaf per subfolder.
  leaf_folders = toset([
    for f in local.blueprint_list : dirname(f.path)
    if basename(f.path) == "managed_blueprints.json"
  ])

  # Custom blueprint schema files per leaf folder - the file path is passed
  # through as-is (the document-data-extraction module reads the file itself).
  leaf_custom_blueprint_files = {
    for folder in local.leaf_folders : folder => [
      for f in local.blueprint_list : "${local.blueprint_path}/${f.path}"
      if dirname(f.path) == folder && basename(f.path) != "managed_blueprints.json"
    ]
  }

  # AWS-managed blueprint ARNs per leaf folder - managed_blueprints.json's
  # content (not path) is what's needed here.
  leaf_managed_blueprint_arns = {
    for folder in local.leaf_folders : folder => [
      for bp in jsondecode(file("${local.blueprint_path}/${folder}/managed_blueprints.json")) : bp.arn
    ]
  }

  # Parent folders: the top-level directory name of every leaf folder (e.g.
  # "income/employer_income" -> "income", "identity" -> "identity"). Grouping
  # by parent - rather than by every individual leaf - merges nested
  # categories' blueprints into one list per parent instead of one per leaf,
  # which is what keeps document_type_folders at exactly one BDA project per
  # parent category.
  parent_folders = toset([for folder in local.leaf_folders : element(split("/", folder), 0)])

  # Custom files and managed ARNs stay in separate maps (rather than one
  # combined list) because the document-data-extraction module takes them as
  # two distinct inputs: blueprint_file_paths and blueprint_arns.
  parent_custom_blueprint_files = {
    for parent in local.parent_folders : parent => distinct(flatten([
      for folder, files in local.leaf_custom_blueprint_files : files
      if element(split("/", folder), 0) == parent
    ]))
  }

  parent_managed_blueprint_arns = {
    for parent in local.parent_folders : parent => distinct(flatten([
      for folder, arns in local.leaf_managed_blueprint_arns : arns
      if element(split("/", folder), 0) == parent
    ]))
  }

  # One BDA project per top-level document-type category. Flat categories
  # (identity, expenses, assets) and grouped categories (income,
  # supporting_records) both end up keyed by their top-level folder name here.
  document_type_folders = local.parent_folders
}

module "bedrock_data_automation" {
  for_each = local.document_type_folders
  source   = "../../modules/document-data-extraction"

  providers = {
    aws   = aws.bda
    awscc = awscc.bda
  }

  name        = "${local.service_name}-${each.key}"
  description = "BDA project for ${replace(each.key, "_", " ")} documents"

  blueprint_file_paths = local.parent_custom_blueprint_files[each.key]
  blueprint_arns       = local.parent_managed_blueprint_arns[each.key]

  standard_output_configuration = {
    document = {
      extraction = {
        granularity  = { types = ["PAGE"] }
        bounding_box = { state = "ENABLED" }
      }
      output_format = {
        additional_file_format = { state = "DISABLED" }
        text_format            = { types = ["PLAIN_TEXT"] }
      }
    }
    image = {
      extraction = {
        bounding_box = { state = "ENABLED" }
        category     = { state = "ENABLED", types = ["TEXT_DETECTION", "LOGOS"] }
      }
      generative_field = { state = "ENABLED", types = ["IMAGE_SUMMARY"] }
    }
  }

  tags = {
    project     = var.project_name
    environment = var.environment
    category    = each.key
  }
}


# --- API (API Gateway + Lambda) ---

module "api_gateway" {
  source = "../../modules/api-gateway"

  function_name = "${local.service_name}-api"
  description   = "DocumentAI HTTP API handler"
  image_uri     = "${module.ecr.repository_url}:${var.image_tag}"
  timeout       = 30
  memory_size   = 1024

  environment_variables = local.api_lambda_env_vars

  policy_arns = local.api_policy_arns
}

# --- Lambda Workers ---

locals {
  lambda_image_uri = "${module.ecr.repository_url}:${var.image_tag}"

  # CORS origins are derived from the managed admin/demo CloudFront
  # distributions so they can never drift to a wildcard or a stale value.
  # extra_cors_allowed_origins is the plan/apply injection point for anything
  # not managed here (e.g. http://localhost:3000 during UI development).
  #
  # Enforced by the FastAPI app (Starlette CORSMiddleware), not the gateway:
  # the single $default route forwards OPTIONS preflight to Lambda, so the app
  # is the only layer that can answer it. Passed only to the API Lambda via
  # api_lambda_env_vars below.
  cors_allowed_origins = concat(
    [module.admin_ui.url, module.demo_ui.url],
    var.extra_cors_allowed_origins,
  )

  lambda_env_vars = merge(
    {
      # Per-category project IDs - prefix stripped to save env space. App reconstructs
      # full ARN via BDA_PROJECT_ARN_PREFIX + BDA_PROJECT_ID_{CATEGORY}.
      # Adding/removing a folder in infra/document-types automatically injects/removes its entry.
      for k, v in module.bedrock_data_automation : "BDA_PROJECT_ID_${upper(k)}" => regex("^.*/(.+)$", v.project_arn)[0]
    },
    {
      ENVIRONMENT                                               = var.environment
      DOCUMENTAI_DOCUMENT_METADATA_TABLE_NAME                   = module.document_metadata.table_name
      DOCUMENTAI_DOCUMENT_METADATA_JOB_ID_INDEX_NAME            = local.gsi_job_id
      DOCUMENTAI_DOCUMENT_METADATA_EXTERNAL_DOC_ID_INDEX_NAME   = local.gsi_external_document_id
      DOCUMENTAI_DOCUMENT_METADATA_BDA_INVOCATION_ID_INDEX_NAME = local.gsi_bda_invocation_id
      DOCUMENTAI_DOCUMENT_METADATA_TENANT_INDEX_NAME            = local.gsi_tenant_id
      DOCUMENTAI_DOCUMENT_METADATA_STATUS_CREATED_AT_INDEX_NAME = local.gsi_status_created_at
      DOCUMENTAI_DOCUMENT_METADATA_BATCH_ID_INDEX_NAME          = local.gsi_batch_id
      API_KEYS_TABLE_NAME                                       = module.api_keys.table_name
      API_KEYS_TENANT_INDEX_NAME                                = local.gsi_api_keys_tenant_index
      TENANTS_TABLE_NAME                                        = module.tenants.table_name
      TENANT_REQUEST_COUNTS_TABLE_NAME                          = module.tenant_request_counts.table_name
      AUDIT_EVENTS_TABLE_NAME                                   = module.audit_events.table_name
      EXTRACTION_RULES_TABLE_NAME                               = module.extraction_rules.table_name
      DOCUMENT_CATEGORIES_TABLE_NAME                            = module.document_categories.table_name
      DOCUMENTAI_DOCUMENT_BATCHES_TABLE_NAME                    = module.document_batches.table_name
      DOCUMENTAI_DOCUMENT_BUILD_TABLE_NAME                      = module.document_builds.table_name
      DOCUMENTAI_INPUT_LOCATION                                 = "s3://${module.input_bucket.bucket_name}/${local.input_prefix}"
      DOCUMENTAI_DEMO_INPUT_LOCATION                            = "s3://${module.input_bucket.bucket_name}/${local.demo_input_prefix}"
      DOCUMENTAI_PREPROCESSING_LOCATION                         = "s3://${module.input_bucket.bucket_name}/preprocessing"
      DOCUMENTAI_OUTPUT_LOCATION                                = "s3://${module.output_bucket.bucket_name}/processed"
      DDB_METRICS_INPUT_QUEUE_URL                               = module.metrics_queue.queue_url
      OCR_MAPPING_QUEUE_URL                                     = module.ocr_mapping_queue.queue_url
      DDB_EXPORT_BUCKET_NAME                                    = module.metrics_bucket.bucket_name
      DDB_RAW_DATA_TABLE_NAME                                   = module.analytics.raw_metrics_table_name
      GLUE_DATABASE_NAME                                        = module.analytics.database_name
      ATHENA_WORKGROUP_NAME                                     = module.analytics.workgroup_name
      # project_arn's prefix and profile_arn are identical across all
      # per-category BDA projects (same account/region/profile) - any one
      # project in the map can supply them, so the first value is used as
      # the reference rather than hard-coding a specific category key.
      BDA_PROJECT_ARN_PREFIX                         = regex("^(.*)/", values(module.bedrock_data_automation)[0].project_arn)[0]
      BDA_PROFILE_ARN                                = values(module.bedrock_data_automation)[0].profile_arn
      BDA_REGION                                     = var.bda_region
      BEDROCK_CLASSIFICATION_MODEL_ID_PARAM          = "${local.ssm_prefix}/models/classification-model-id"
      BEDROCK_BOUNDING_BOX_MODEL_ID_PARAM            = "${local.ssm_prefix}/models/bounding-box-model-id"
      BEDROCK_BLUR_QUADRANT_MODEL_ID_PARAM           = "${local.ssm_prefix}/models/blur-quadrant-model-id"
      BEDROCK_SUPPLEMENTAL_EXTRACTION_MODEL_ID_PARAM = "${local.ssm_prefix}/models/supplemental-extraction-model-id"
      SSM_PREFIX                                     = local.ssm_prefix
      MAX_BDA_INVOKE_RETRY_ATTEMPTS                  = local.max_bda_invoke_retry_attempts
      API_AUTH_ENABLED                               = local.api_auth_enabled
      API_AUTH_CACHE_TTL                             = local.api_auth_cache_ttl
      SES_ENABLED                                    = local.ses_enabled
      SES_SENDER                                     = "noreply@${local.ses_sender_domain}"
      SLACK_CONFIG_PARAM                             = "${local.ssm_prefix}/slack-config"
      EMAIL_NOTIFICATION_RECIPIENTS_TABLE_NAME       = module.email_notification_recipients.table_name
      APP_BASE_URL                                   = module.admin_ui.url
      API_AUTH_INSECURE_SHARED_KEY_PARAM             = "/${var.project_name}/${var.environment}/api-auth-insecure-shared-key"
      COGNITO_USER_POOL_ID                           = module.identity_provider.user_pool_id
      COGNITO_CLIENT_ID                              = module.identity_provider.client_id
      OTEL_SDK_DISABLED                              = tostring(!var.otel_enabled)
      OTEL_SERVICE_NAME                              = var.otel_service_name
      OTEL_EXPORTER_OTLP_ENDPOINT                    = var.otel_exporter_otlp_endpoint
      OTEL_AWS_APPLICATION_SIGNALS_ENABLED           = tostring(var.otel_enabled)
      OTEL_METRICS_EXPORTER                          = "awsemf"
      OTEL_EXPORTER_OTLP_LOGS_HEADERS                = "x-aws-metric-namespace=${var.otel_service_name}"
      TEXTRACT_FORM_COMPLETION_TOPIC_ARN             = aws_sns_topic.textract_form_completion.arn
      TEXTRACT_SNS_ROLE_ARN                          = aws_iam_role.textract_sns.arn
  })

  # API Lambda env: the shared worker map, minus the Athena/Glue vars that only
  # the metrics-aggregator/usage-report workers read, plus CORS_ALLOWED_ORIGINS.
  # BDA_PROJECT_ID_* is also dropped - only the document_processor worker (via
  # bda_invoker.py) and the offline pull-blueprint-schemas CLI (via schemas.py)
  # call get_bda_project_arns(); the API Lambda has no runtime path that does,
  # since get_all_schemas() reads a preloaded static file instead of calling
  # BDA directly. Dropping these keeps the API function under the 4KB Lambda
  # env limit once CORS is added.
  api_lambda_env_vars = merge(
    {
      for k, v in local.lambda_env_vars : k => v
      if !contains(["ATHENA_WORKGROUP_NAME", "GLUE_DATABASE_NAME", "DDB_RAW_DATA_TABLE_NAME"], k)
      && !startswith(k, "BDA_PROJECT_ID_")
    },
    {
      CORS_ALLOWED_ORIGINS = jsonencode(local.cors_allowed_origins)
    },
  )

  # Worker env, minus BDA_PROJECT_ID_*: only document-processor (via bda_invoker.py)
  # calls get_bda_project_arns() among the worker Lambdas below, same reasoning as
  # api_lambda_env_vars above.
  worker_env_vars_without_bda_project_ids = {
    for k, v in local.lambda_env_vars : k => v
    if !startswith(k, "BDA_PROJECT_ID_")
  }

  api_policy_arns = {
    ddb      = aws_iam_policy.ddb_access_api.arn
    s3       = aws_iam_policy.s3_api.arn
    bedrock  = aws_iam_policy.bedrock_api.arn
    cognito  = aws_iam_policy.cognito_user_mgmt.arn
    pipeline = aws_iam_policy.pipeline_api.arn
    textract = aws_iam_policy.textract_detect_text.arn
  }

  worker_policy_arns = {
    "document-processor" = {
      ddb      = aws_iam_policy.ddb_access_workers.arn
      s3       = aws_iam_policy.s3_document_read_write.arn
      bedrock  = aws_iam_policy.document_processor.arn
      pipeline = aws_iam_policy.metrics_producer.arn
    }
    "bda-result-processor" = {
      ddb      = aws_iam_policy.ddb_access_workers.arn
      s3       = aws_iam_policy.s3_document_read_write.arn
      bedrock  = aws_iam_policy.bda_result_processor.arn
      pipeline = aws_iam_policy.metrics_producer.arn
    }
    "form-result-processor" = {
      ddb      = aws_iam_policy.ddb_access_workers.arn
      s3       = aws_iam_policy.s3_document_read_write.arn
      textract = aws_iam_policy.form_result_processor.arn
      pipeline = aws_iam_policy.metrics_producer.arn
    }
    "ocr-mapping-processor" = {
      ddb      = aws_iam_policy.ddb_access_workers.arn
      s3       = aws_iam_policy.s3_document_read_write.arn
      bedrock  = aws_iam_policy.ocr_mapping_processor.arn
      pipeline = aws_iam_policy.metrics_producer.arn
    }
    "metrics-processor" = {
      s3       = aws_iam_policy.s3_metrics_write.arn
      pipeline = aws_iam_policy.cloudwatch_ssm.arn
    }
    "metrics-aggregator" = {
      s3       = aws_iam_policy.s3_metrics_read_write.arn
      pipeline = aws_iam_policy.metrics_aggregator.arn
    }
    "usage-report" = {
      s3       = aws_iam_policy.s3_metrics_read_write.arn
      pipeline = aws_iam_policy.metrics_aggregator.arn
    }
    "usage-digest" = {
      digest = aws_iam_policy.usage_digest.arn
    }
    "document-reaper" = {
      ddb      = aws_iam_policy.ddb_reaper.arn
      bedrock  = aws_iam_policy.bedrock_reaper.arn
      pipeline = aws_iam_policy.cloudwatch_ssm.arn
    }
    "presigned-processor" = {
      ddb      = aws_iam_policy.ddb_access_workers.arn
      s3       = aws_iam_policy.s3_document_read_write.arn
      pipeline = aws_iam_policy.metrics_producer.arn
      textract = aws_iam_policy.textract_detect_text.arn
    }
    "purged-file-processor" = {
      ddb = aws_iam_policy.ddb_purged_file_processor.arn
    }
    "malware-processor" = {
      ddb = aws_iam_policy.guardduty_malware_processor.arn
    }
  }
}

# --- Monitoring (CloudWatch dashboard + alarms + SNS) ---

module "monitoring" {
  source = "../../modules/monitoring"

  name_prefix  = local.service_name
  project_name = var.project_name
  environment  = var.environment
  region       = var.region

  # Dashboard in every env; alarms controlled by var.create_alarms (default false).
  create_dashboard = true
  create_alarms    = var.create_alarms

  alarm_emails = var.alarm_emails
  slack        = var.slack_config

  # API Gateway
  api_gateway_id  = module.api_gateway.api_id
  api_log_metrics = module.api_gateway.api_log_metrics

  # Worker Lambdas
  workers = {
    "Document Processor" = {
      function_name   = module.workers["document-processor"].function_name
      timeout_seconds = local.worker_timeout_seconds
      pipeline        = true
      scheduled       = false
    }
    "BDA Result Processor" = {
      function_name   = module.workers["bda-result-processor"].function_name
      timeout_seconds = local.worker_timeout_seconds
      pipeline        = true
      scheduled       = false
    }
    "Form Result Processor" = {
      function_name   = module.workers["form-result-processor"].function_name
      timeout_seconds = local.worker_timeout_seconds
      pipeline        = true
      scheduled       = false
    }
    "OCR Mapping Processor" = {
      function_name   = module.workers["ocr-mapping-processor"].function_name
      timeout_seconds = local.worker_timeout_seconds
      pipeline        = true
      scheduled       = false
    }
    "Metrics Processor" = {
      function_name   = module.workers["metrics-processor"].function_name
      timeout_seconds = local.worker_timeout_seconds
      pipeline        = false
      scheduled       = false
    }
    "Metrics Aggregator" = {
      function_name             = module.workers["metrics-aggregator"].function_name
      timeout_seconds           = local.worker_timeout_seconds
      pipeline                  = false
      scheduled                 = true
      invocation_window_seconds = 600
    }
    # invocation_window_seconds = 86400: current-month cron fires daily, so a full
    # day with zero runs means the schedule is broken. Note: on first apply with
    # create_alarms = true the alarm starts in ALARM until the next daily run lands
    # (~up to 24 hours) - expected bring-up behavior, not a recurring false positive.
    "Usage Report" = {
      function_name             = module.workers["usage-report"].function_name
      timeout_seconds           = local.worker_timeout_seconds
      pipeline                  = false
      scheduled                 = true
      invocation_window_seconds = 86400
    }
    # Hourly like the reaper; most runs exit early (not yet the configured send time).
    "Usage Digest" = {
      function_name             = module.workers["usage-digest"].function_name
      timeout_seconds           = local.worker_timeout_seconds
      pipeline                  = false
      scheduled                 = true
      invocation_window_seconds = 7200
    }
    "Document Reaper" = {
      function_name             = module.workers["document-reaper"].function_name
      timeout_seconds           = local.worker_timeout_seconds
      pipeline                  = false
      scheduled                 = true
      invocation_window_seconds = 7200
    }
    "Purged File Processor" = {
      function_name   = module.workers["purged-file-processor"].function_name
      timeout_seconds = local.worker_timeout_seconds
      pipeline        = false
      scheduled       = false
    }
  }

  # API Lambda
  api_lambda_function_name   = module.api_gateway.function_name
  api_lambda_timeout_seconds = 30

  # Queues
  metrics_queue_name             = module.metrics_queue.queue_name
  metrics_queue_dlq_name         = module.metrics_queue.dlq_name
  document_processor_dlq_name    = module.workers["document-processor"].dlq_name
  bda_output_dlq_name            = module.workers["bda-result-processor"].dlq_name
  ocr_mapping_queue_dlq_name     = module.workers["ocr-mapping-processor"].dlq_name
  presigned_processor_dlq_name   = module.workers["presigned-processor"].dlq_name
  purged_file_processor_dlq_name = module.workers["purged-file-processor"].dlq_name
}

# --- IAM Policies (see policies.tf) ---

# Workers share all config except their command and trigger. The trigger types
# differ (S3 / SQS / schedule), so they can't live in one map value without making
# the map heterogeneous (which for_each rejects). Instead the command map drives
# for_each and each trigger is resolved from its own homogeneous lookup map.
locals {
  worker_configs = {
    "document-processor" = {
      command     = ["documentai_api.jobs.document_processor.handler.handler"]
      description = "Invokes BDA for each uploaded document and writes initial metadata"
      # 4 GB: BDA response payloads + image preprocessing can be large; higher memory
      # also gives ~2.5 vCPUs which reduces per-document wall-clock time.
      memory_size = 4096
    }
    "bda-result-processor" = {
      command     = ["documentai_api.jobs.bda_result_processor.handler.handler"]
      description = "Processes BDA output and updates document metadata"
      memory_size = 1024
    }
    "form-result-processor" = {
      command     = ["documentai_api.jobs.form_result_processor.handler.handler"]
      description = "Maps Textract output for standard forms to fields and classifies the result"
      # 4 GB: radio/checkbox pixel reads render pages at 300 DPI and scan for circles, which
      # is CPU-bound. tested a sample WH-380-E document with 12 radio groups 
      # (27 option circles on the scan fixture); with a 1024 MB (~0.6 vCPU) deployed
      # Lambda, the match_radios application logic check took ~6.9s vs ~1s locally.
      memory_size = 4096
    }
    "ocr-mapping-processor" = {
      command     = ["documentai_api.jobs.ocr_mapping_processor.handler.handler"]
      description = "Maps OCR word blocks to extracted fields via Nova"
      memory_size = 1024
    }
    "metrics-processor" = {
      command     = ["documentai_api.jobs.metrics_processor.handler.handler"]
      description = "Writes per-request metrics from SQS into S3"
      memory_size = 1024
    }
    "metrics-aggregator" = {
      command     = ["documentai_api.jobs.metrics_aggregator.handler.handler"]
      description = "Aggregates raw S3 metrics into Athena-queryable Parquet"
      memory_size = 1024
    }
    "usage-report" = {
      command     = ["documentai_api.jobs.usage_report.handler.handler"]
      description = "Generates monthly per-tenant usage reports"
      memory_size = 1024
    }
    "usage-digest" = {
      command     = ["documentai_api.jobs.usage_digest.handler.handler"]
      description = "Emails the daily usage digest at the send time set in admin Settings"
      memory_size = 512
    }
    "document-reaper" = {
      command     = ["documentai_api.jobs.document_reaper.handler.handler"]
      description = "Resolves documents stuck in PROCESSING by checking BDA job status"
      memory_size = 1024
    }
    "presigned-processor" = {
      command     = ["documentai_api.jobs.presigned_processor.handler.handler"]
      description = "Converts presigned uploads (HEIC, WebP, etc.) and moves them to input for processing"
      memory_size = 1024
    }
    "purged-file-processor" = {
      command     = ["documentai_api.jobs.purged_file_processor.handler.handler"]
      description = "Stamps s3InputPurgedAt or s3OutputPurgedAt on the DDB record when S3 lifecycle expires a file"
      memory_size = 512
    }
    "malware-processor" = {
      command     = ["documentai_api.jobs.malware_processor.handler.handler"]
      description = "Quarantines files flagged by GuardDuty S3 Malware Protection: deletes from S3 and marks DDB record FAILED"
      memory_size = 512
    }
  }
}

module "workers" {
  for_each = local.worker_configs
  source   = "../../modules/worker"

  function_name         = "${local.service_name}-${each.key}"
  description           = each.value.description
  image_uri             = local.lambda_image_uri
  command               = each.value.command
  timeout               = local.worker_timeout_seconds
  memory_size           = each.value.memory_size
  environment_variables = each.key == "document-processor" ? local.lambda_env_vars : local.worker_env_vars_without_bda_project_ids
  policy_arns           = local.worker_policy_arns[each.key]

  s3_trigger = lookup({
    "document-processor"   = { source_bucket = module.input_bucket.bucket_name, path_prefix = "input/" }
    "bda-result-processor" = { source_bucket = module.output_bucket.bucket_name, path_prefix = "processed/", path_suffix = "job_metadata.json" }
    "presigned-processor"  = { source_bucket = module.input_bucket.bucket_name, path_prefix = "preprocessing/", path_suffix = "/presigned/*" }
  }, each.key, null)

  sns_trigger = lookup({
    "form-result-processor" = { topic_arn = aws_sns_topic.textract_form_completion.arn }
  }, each.key, null)

  sqs_trigger = lookup({
    "metrics-processor"     = { queue_arn = module.metrics_queue.queue_arn, batch_size = 10, max_batching_window_seconds = 300 }
    "ocr-mapping-processor" = { queue_arn = module.ocr_mapping_queue.queue_arn, batch_size = 1, max_batching_window_seconds = 0 }
  }, each.key, null)

  s3_lifecycle_triggers = lookup({
    "purged-file-processor" = [
      { name = "input", source_bucket = module.input_bucket.bucket_name, path_prefix = "${local.input_prefix}/" },
      { name = "output", source_bucket = module.output_bucket.bucket_name, path_prefix = "${local.output_prefix}/" },
    ]
  }, each.key, [])

  schedules = lookup({
    "metrics-aggregator" = [
      { name = "current-day", schedule_expression = "rate(5 minutes)", input = { mode = "today", overwrite = "true" } },
      { name = "prior-day", schedule_expression = "cron(0 2 * * ? *)", input = { mode = "yesterday", overwrite = "true" } },
    ]
    "usage-report" = [
      { name = "current-month", schedule_expression = "cron(0 6 * * ? *)", input = { month = "current" } },
      { name = "previous-month", schedule_expression = "cron(0 6 1-5 * ? *)", input = { month = "previous" } },
    ]
    # Hourly; the job sends once the configured local send time (SSM, set in admin
    # Settings) has passed and the 06:00 UTC usage report has written yesterday's files.
    "usage-digest" = [
      { name = "hourly", schedule_expression = "cron(5 * * * ? *)" }
    ]
    "document-reaper" = [
      { name = "hourly", schedule_expression = "cron(0 * * * ? *)" }
    ]
  }, each.key, [])
}
