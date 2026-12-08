data "aws_region" "current" {}

# --- IAM ---

data "aws_iam_policy_document" "assume_role" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "this" {
  name               = "${var.function_name}-role"
  assume_role_policy = data.aws_iam_policy_document.assume_role.json
}

resource "aws_iam_role_policy_attachment" "basic_execution" {
  role       = aws_iam_role.this.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy_attachment" "vpc_access" {
  count      = var.vpc_config != null ? 1 : 0
  role       = aws_iam_role.this.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"
}

resource "aws_iam_role_policy_attachment" "xray" {
  role       = aws_iam_role.this.name
  policy_arn = "arn:aws:iam::aws:policy/AWSXRayDaemonWriteAccess"
}

resource "aws_iam_role_policy_attachment" "application_signals" {
  role       = aws_iam_role.this.name
  policy_arn = "arn:aws:iam::aws:policy/CloudWatchLambdaApplicationSignalsExecutionRolePolicy"
}

resource "aws_iam_role_policy_attachment" "extra" {
  for_each   = var.policy_arns
  role       = aws_iam_role.this.name
  policy_arn = each.value
}

# SQS permissions for Lambda
resource "aws_iam_role_policy" "sqs_access" {
  count = var.sqs_trigger != null ? 1 : 0
  name  = "${var.function_name}-sqs"
  role  = aws_iam_role.this.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "sqs:ReceiveMessage",
        "sqs:DeleteMessage",
        "sqs:GetQueueAttributes",
      ]
      Resource = [var.sqs_trigger.queue_arn]
    }]
  })
}

# --- Lambda Function ---

resource "aws_lambda_function" "this" {
  function_name = var.function_name
  description   = var.description
  role          = aws_iam_role.this.arn
  package_type  = "Image"
  image_uri     = var.image_uri
  timeout       = var.timeout
  memory_size   = var.memory_size

  image_config {
    command = var.command
  }

  environment {
    variables = var.environment_variables
  }

  # Required for OTEL traces to reach X-Ray, not optional: the aws-otel-python-instrumentation
  # layer falls back to Lambda's native X-Ray daemon (UDP, 127.0.0.1:2000) whenever no explicit
  # traces OTLP endpoint is set. That daemon only runs when Active Tracing is on - without it,
  # spans are generated normally but every export silently vanishes. See docs/documentai-api/observability.md.
  tracing_config {
    mode = "Active"
  }

  dynamic "vpc_config" {
    for_each = var.vpc_config != null ? [1] : []
    content {
      subnet_ids         = var.vpc_config.subnet_ids
      security_group_ids = var.vpc_config.security_group_ids
    }
  }
}

# --- DLQ for failed EventBridge invocations ---

resource "aws_sqs_queue" "dlq" {
  count = var.s3_trigger != null || var.sns_trigger != null || length(var.s3_lifecycle_triggers) > 0 ? 1 : 0
  name  = "${var.function_name}-dlq"

  message_retention_seconds = 1209600 # 14 days
}

# --- EventBridge Rule (S3 → Lambda) ---

locals {
  s3_key_filter = var.s3_trigger == null ? [] : (
    var.s3_trigger.path_suffix != null
    ? [{ wildcard = "${var.s3_trigger.path_prefix}*${var.s3_trigger.path_suffix}" }]
    : [{ prefix = var.s3_trigger.path_prefix }]
  )
}

resource "aws_cloudwatch_event_rule" "s3_trigger" {
  count = var.s3_trigger != null ? 1 : 0
  name  = "${var.function_name}-s3-trigger"

  event_pattern = jsonencode({
    source      = ["aws.s3"]
    detail-type = ["Object Created"]
    detail = {
      bucket = { name = [var.s3_trigger.source_bucket] }
      object = { key = local.s3_key_filter }
    }
  })
}

resource "aws_cloudwatch_event_target" "lambda" {
  count     = var.s3_trigger != null ? 1 : 0
  rule      = aws_cloudwatch_event_rule.s3_trigger[0].name
  target_id = var.function_name
  arn       = aws_lambda_function.this.arn

  dead_letter_config {
    arn = aws_sqs_queue.dlq[0].arn
  }

  retry_policy {
    maximum_event_age_in_seconds = 3600
    maximum_retry_attempts       = 3
  }
}

resource "aws_lambda_permission" "eventbridge_s3" {
  count         = var.s3_trigger != null ? 1 : 0
  statement_id  = "AllowEventBridgeS3Invoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.this.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.s3_trigger[0].arn
}

# --- S3 Lifecycle Expiration → Lambda (one rule per trigger, keyed by its short name) ---

resource "aws_cloudwatch_event_rule" "s3_lifecycle_trigger" {
  for_each = { for t in var.s3_lifecycle_triggers : t.name => t }
  name     = "${var.function_name}-lc-${each.key}"

  event_pattern = jsonencode({
    source      = ["aws.s3"]
    detail-type = ["Object Deleted"]
    detail = {
      bucket = { name = [each.value.source_bucket] }
      object = { key = [{ prefix = each.value.path_prefix }] }
      reason = ["Lifecycle Expiration"]
    }
  })
}

resource "aws_cloudwatch_event_target" "s3_lifecycle_trigger" {
  for_each  = { for t in var.s3_lifecycle_triggers : t.name => t }
  rule      = aws_cloudwatch_event_rule.s3_lifecycle_trigger[each.key].name
  target_id = "${var.function_name}-lc-${each.key}"
  arn       = aws_lambda_function.this.arn

  dead_letter_config {
    arn = aws_sqs_queue.dlq[0].arn
  }

  retry_policy {
    maximum_event_age_in_seconds = 3600
    maximum_retry_attempts       = 3
  }
}

resource "aws_lambda_permission" "s3_lifecycle_trigger" {
  for_each      = { for t in var.s3_lifecycle_triggers : t.name => t }
  statement_id  = "AllowEventBridgeLifecycle-${each.key}"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.this.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.s3_lifecycle_trigger[each.key].arn
}

# --- SNS → Lambda subscription ---

resource "aws_lambda_permission" "sns_trigger" {
  count         = var.sns_trigger != null ? 1 : 0
  statement_id  = "AllowSNSInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.this.function_name
  principal     = "sns.amazonaws.com"
  source_arn    = var.sns_trigger.topic_arn
}

resource "aws_sns_topic_subscription" "lambda" {
  count     = var.sns_trigger != null ? 1 : 0
  topic_arn = var.sns_trigger.topic_arn
  protocol  = "lambda"
  endpoint  = aws_lambda_function.this.arn

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq[0].arn
  })
}

# --- DLQ queue policy ---
# SNS and EventBridge can only write undeliverable messages to the DLQ if its resource policy
# lets them; without this they are dropped silently. Each statement is scoped to its own source.

data "aws_iam_policy_document" "dlq" {
  count = var.s3_trigger != null || var.sns_trigger != null || length(var.s3_lifecycle_triggers) > 0 ? 1 : 0

  dynamic "statement" {
    for_each = var.sns_trigger != null ? [1] : []
    content {
      sid       = "AllowSNSDeadLetter"
      effect    = "Allow"
      actions   = ["sqs:SendMessage"]
      resources = [aws_sqs_queue.dlq[0].arn]

      principals {
        type        = "Service"
        identifiers = ["sns.amazonaws.com"]
      }

      condition {
        test     = "ArnEquals"
        variable = "aws:SourceArn"
        values   = [var.sns_trigger.topic_arn]
      }
    }
  }

  dynamic "statement" {
    for_each = var.s3_trigger != null ? [1] : []
    content {
      sid       = "AllowEventBridgeDeadLetter"
      effect    = "Allow"
      actions   = ["sqs:SendMessage"]
      resources = [aws_sqs_queue.dlq[0].arn]

      principals {
        type        = "Service"
        identifiers = ["events.amazonaws.com"]
      }

      condition {
        test     = "ArnEquals"
        variable = "aws:SourceArn"
        values   = [aws_cloudwatch_event_rule.s3_trigger[0].arn]
      }
    }
  }

  dynamic "statement" {
    for_each = length(var.s3_lifecycle_triggers) > 0 ? [1] : []
    content {
      sid       = "AllowEventBridgeLifecycleDeadLetter"
      effect    = "Allow"
      actions   = ["sqs:SendMessage"]
      resources = [aws_sqs_queue.dlq[0].arn]

      principals {
        type        = "Service"
        identifiers = ["events.amazonaws.com"]
      }

      condition {
        test     = "ArnLike"
        variable = "aws:SourceArn"
        values   = [for rule in aws_cloudwatch_event_rule.s3_lifecycle_trigger : rule.arn]
      }
    }
  }
}

resource "aws_sqs_queue_policy" "dlq" {
  count     = var.s3_trigger != null || var.sns_trigger != null || length(var.s3_lifecycle_triggers) > 0 ? 1 : 0
  queue_url = aws_sqs_queue.dlq[0].id
  policy    = data.aws_iam_policy_document.dlq[0].json
}

# --- SQS Event Source Mapping ---

resource "aws_lambda_event_source_mapping" "sqs" {
  count                              = var.sqs_trigger != null ? 1 : 0
  event_source_arn                   = var.sqs_trigger.queue_arn
  function_name                      = aws_lambda_function.this.arn
  batch_size                         = var.sqs_trigger.batch_size
  maximum_batching_window_in_seconds = var.sqs_trigger.max_batching_window_seconds
}

# --- EventBridge Schedules (with optional input payloads) ---

resource "aws_cloudwatch_event_rule" "schedules" {
  for_each            = { for s in var.schedules : s.name => s }
  name                = "${var.function_name}-${each.key}"
  schedule_expression = each.value.schedule_expression
}

resource "aws_cloudwatch_event_target" "schedules" {
  for_each  = { for s in var.schedules : s.name => s }
  rule      = aws_cloudwatch_event_rule.schedules[each.key].name
  target_id = "${var.function_name}-${each.key}"
  arn       = aws_lambda_function.this.arn
  input     = each.value.input != null ? jsonencode(each.value.input) : null
}

resource "aws_lambda_permission" "schedules" {
  for_each      = { for s in var.schedules : s.name => s }
  statement_id  = "AllowEventBridge-${each.key}"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.this.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.schedules[each.key].arn
}
