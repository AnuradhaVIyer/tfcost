"""GDPR control mappings for terminal compliance reporting."""

CHECKS = [
    ("GDPR", "EFS encryption at rest", "aws_efs_file_system", "SEC012"),
    ("GDPR", "Secrets Manager in use", "aws_secretsmanager_secret", None),
]
