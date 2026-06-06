"""SOC 2 control mappings for terminal compliance reporting."""

CHECKS = [
    ("SOC2", "DynamoDB PITR enabled", "aws_dynamodb_table", "SEC009"),
    ("SOC2", "CloudWatch log retention set", "aws_cloudwatch_log_group", "SEC016"),
]
