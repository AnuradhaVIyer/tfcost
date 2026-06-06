resource "aws_security_group" "web" {
  ingress {
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_db_instance" "mysql" {
  engine                = "mysql"
  instance_class        = "db.t4g.micro"
  allocated_storage     = 20
  storage_encrypted     = false
  publicly_accessible   = true
  deletion_protection   = false
}
