provider "aws" {
  region = "us-east-1"
}

resource "aws_s3_bucket" "assets_use1" {
  bucket = "company-dev-assets-use1"
}

provider "aws" {
  alias  = "euc1"
  region = "eu-central-1"
}

resource "aws_s3_bucket" "assets_euc1" {
  provider = aws.euc1
  bucket   = "company-dev-assets-euc1"
}
