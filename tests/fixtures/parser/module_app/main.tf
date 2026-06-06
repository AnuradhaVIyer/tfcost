module "app" {
  source = "./modules/app"

  environment = "prod"
  instance_type = "t3.small"
}
