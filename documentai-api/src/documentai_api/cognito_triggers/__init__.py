"""Cognito Lambda triggers that run outside the API container image.

Each module here is packaged on its own as a small zip (see the identity-provider Terraform
module), not baked into the API image. Cognito gives triggers 5 seconds, so these modules must
stay fast to start: import only the standard library and boto3, and never import the rest of
`documentai_api`.
"""
