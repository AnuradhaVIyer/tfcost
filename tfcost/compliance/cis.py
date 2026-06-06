"""CIS control mappings for terminal compliance reporting."""

CHECKS = [
    ("CIS 2.1.1", "S3 Block Public Access", "aws_s3_bucket", "SEC004"),
    ("CIS 2.2.1", "EBS encryption at rest", "aws_ebs_volume", "SEC005"),
    ("CIS 2.3.1", "RDS encryption at rest", "aws_db_instance", "SEC006"),
    ("CIS 2.3.2", "RDS not publicly accessible", "aws_db_instance", "SEC007"),
    ("CIS 4.1", "No unrestricted SG ingress", "aws_security_group", "SEC001"),
    ("CIS 4.2", "SSH not open to internet", "aws_security_group", "SEC002"),
    ("CIS 4.3", "RDP not open to internet", "aws_security_group", "SEC003"),
    ("CIS 3.7", "KMS key rotation enabled", "aws_kms_key", "SEC015"),
]
