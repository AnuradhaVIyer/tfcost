resource "aws_s3_bucket" "assets" {
  bucket = "company-dev-assets"
}

resource "aws_db_instance" "mysql" {
  engine            = "mysql"
  instance_class    = "db.t4g.micro"
  allocated_storage = 20
  storage_type      = "gp2"
  multi_az          = false
}

resource "aws_eks_cluster" "main" {
  name    = "example"
  version = "1.31"
}
