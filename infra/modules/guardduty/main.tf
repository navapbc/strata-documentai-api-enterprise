# GuardDuty detector (one per account/region - use count to make it optional).
# If a detector already exists in the account, import it rather than creating a new one:
#   terraform import module.guardduty.aws_guardduty_detector.this <detector-id>
resource "aws_guardduty_detector" "this" {
  count  = var.create_detector ? 1 : 0
  enable = true
}

locals {
  detector_id = var.create_detector ? aws_guardduty_detector.this[0].id : var.existing_detector_id
}

# Malware Protection plan scoped to the input bucket only.
# GuardDuty scans every object on PutObject and tags it with:
#   GuardDutyMalwareScanStatus = NO_THREATS_FOUND | THREATS_FOUND | UNSUPPORTED | ACCESS_DENIED | FAILED
resource "aws_guardduty_malware_protection_plan" "input_bucket" {
  role = aws_iam_role.guardduty_malware.arn

  protected_resource {
    s3_bucket {
      bucket_name = var.bucket_name

      # Scope scans to the upload prefixes only - skip output/, metrics/, etc.
      object_prefixes = var.scan_prefixes
    }
  }

  actions {
    tagging {
      status = "ENABLED"
    }
  }

  depends_on = [aws_iam_role_policy.guardduty_malware]
}

# EventBridge rule: route GuardDuty S3 Malware Protection scan results for this
# bucket to the malware-processor Lambda. Fires for every scan completion
# (NO_THREATS_FOUND and THREATS_FOUND), unlike "GuardDuty Finding" which only fires for threats.
resource "aws_cloudwatch_event_rule" "malware_finding" {
  name        = "${var.name_prefix}-malware-processor"
  description = "Route GuardDuty S3 malware scan results for ${var.bucket_name} to the malware-processor Lambda"

  event_pattern = jsonencode({
    source      = ["aws.guardduty"]
    detail-type = ["GuardDuty Malware Protection Object Scan Result"]
    detail = {
      s3ObjectDetails = {
        bucketName = [var.bucket_name]
      }
    }
  })
}

resource "aws_cloudwatch_event_target" "malware_finding" {
  rule      = aws_cloudwatch_event_rule.malware_finding.name
  target_id = "${var.name_prefix}-malware-processor"
  arn       = var.malware_processor_lambda_arn
}

resource "aws_lambda_permission" "malware_finding" {
  statement_id  = "AllowGuardDutyMalwareFinding"
  action        = "lambda:InvokeFunction"
  function_name = var.malware_processor_lambda_arn
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.malware_finding.arn
}

data "aws_caller_identity" "current" {}

# --- IAM: role GuardDuty assumes to read objects and write scan tags ---

data "aws_iam_policy_document" "guardduty_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["malware-protection-plan.guardduty.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "guardduty_malware" {
  name               = "${var.name_prefix}-malware-scan"
  assume_role_policy = data.aws_iam_policy_document.guardduty_assume.json
}

data "aws_iam_policy_document" "guardduty_malware" {
  statement {
    sid     = "ReadObjects"
    actions = ["s3:GetObject", "s3:GetObjectVersion"]
    resources = [
      "${var.bucket_arn}/*",
    ]
  }

  statement {
    sid       = "ListBucket"
    actions   = ["s3:ListBucket"]
    resources = [var.bucket_arn]
  }

  statement {
    sid     = "WriteScanTag"
    actions = ["s3:PutObjectTagging", "s3:GetObjectTagging", "s3:PutObjectVersionTagging", "s3:GetObjectVersionTagging"]
    resources = [
      "${var.bucket_arn}/*",
    ]
  }

  # Required to write the validation object that GuardDuty uses to confirm role permissions.
  statement {
    sid       = "WriteValidationObject"
    actions   = ["s3:PutObject"]
    resources = ["${var.bucket_arn}/malware-protection-resource-validation-object"]
  }

  # Required to receive S3 event notifications for new objects.
  statement {
    sid       = "BucketNotification"
    actions   = ["s3:PutBucketNotification", "s3:GetBucketNotification"]
    resources = [var.bucket_arn]
  }

  # Required to manage the EventBridge rule GuardDuty creates internally.
  # Statement 1: mutating actions require the ManagedBy condition (StringLike per AWS docs).
  statement {
    sid = "EventBridgeManageManagedRule"
    actions = [
      "events:PutRule",
      "events:DeleteRule",
      "events:PutTargets",
      "events:RemoveTargets",
    ]
    resources = ["arn:aws:events:${var.region}:${data.aws_caller_identity.current.account_id}:rule/DO-NOT-DELETE-AmazonGuardDutyMalwareProtectionS3*"]

    condition {
      test     = "StringLike"
      variable = "events:ManagedBy"
      values   = ["malware-protection-plan.guardduty.amazonaws.com"]
    }
  }

  # Statement 2: read-only actions need no condition - they carry no mutation risk.
  statement {
    sid       = "EventBridgeDescribeManagedRule"
    actions   = ["events:DescribeRule", "events:ListTargetsByRule"]
    resources = ["arn:aws:events:${var.region}:${data.aws_caller_identity.current.account_id}:rule/DO-NOT-DELETE-AmazonGuardDutyMalwareProtectionS3*"]
  }

  # Required for KMS-encrypted buckets (this project uses aws:kms SSE)
  statement {
    sid       = "KmsDecrypt"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [var.kms_key_arn != null ? var.kms_key_arn : "*"]

    dynamic "condition" {
      for_each = var.kms_key_arn != null ? [1] : []
      content {
        test     = "StringEquals"
        variable = "kms:ViaService"
        values   = ["s3.${var.region}.amazonaws.com"]
      }
    }
  }
}

resource "aws_iam_role_policy" "guardduty_malware" {
  name   = "malware-scan"
  role   = aws_iam_role.guardduty_malware.id
  policy = data.aws_iam_policy_document.guardduty_malware.json
}
