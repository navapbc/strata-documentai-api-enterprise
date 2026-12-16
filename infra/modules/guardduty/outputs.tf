output "detector_id" {
  description = "GuardDuty detector ID."
  value       = local.detector_id
}

output "malware_protection_plan_arn" {
  description = "ARN of the S3 Malware Protection plan."
  value       = aws_guardduty_malware_protection_plan.input_bucket.arn
}
