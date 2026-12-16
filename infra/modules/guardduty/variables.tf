variable "malware_processor_lambda_arn" {
  type        = string
  description = "ARN of the Lambda function that handles GuardDuty malware findings."
}

variable "name_prefix" {
  type        = string
  description = "Prefix for IAM resource names (e.g. the service_name local)."
}

variable "bucket_name" {
  type        = string
  description = "Name of the S3 bucket to protect."
}

variable "bucket_arn" {
  type        = string
  description = "ARN of the S3 bucket to protect."
}

variable "scan_prefixes" {
  type        = list(string)
  description = "Object key prefixes to include in malware scanning. Defaults to scanning the entire bucket."
  default     = []
}

variable "kms_key_arn" {
  type        = string
  description = "ARN of the KMS key used for bucket SSE. Required when the bucket uses a customer-managed key; pass null for aws:kms with the AWS-managed key."
  default     = null
}

variable "region" {
  type        = string
  description = "AWS region, used to scope the KMS ViaService condition."
}

variable "create_detector" {
  type        = bool
  description = "Whether to create a new GuardDuty detector. Set to false if one already exists in the account and provide existing_detector_id instead."
  default     = true
}

variable "existing_detector_id" {
  type        = string
  description = "ID of an existing GuardDuty detector. Only used when create_detector = false."
  default     = null
}
