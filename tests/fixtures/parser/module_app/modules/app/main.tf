variable "environment" {
  type = string
}

variable "instance_type" {
  type = string
  default = "t3.micro"
}

resource "aws_instance" "web" {
  ami           = "ami-123456"
  instance_type = var.instance_type

  tags = {
    Environment = var.environment
  }
}
