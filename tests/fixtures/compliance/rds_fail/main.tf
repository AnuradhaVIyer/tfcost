resource "aws_db_instance" "mysql" {
  engine              = "mysql"
  instance_class      = "db.t4g.micro"
  allocated_storage   = 20
  storage_encrypted   = false
  publicly_accessible = true
}
