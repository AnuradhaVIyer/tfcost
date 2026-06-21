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

resource "aws_lb" "app" {
  name               = "company-dev-app"
  load_balancer_type = "application"
}

resource "aws_nat_gateway" "main" {
  subnet_id = "subnet-12345678"
}

resource "aws_eip" "idle" {
  domain = "vpc"
}

resource "aws_cloudfront_distribution" "cdn" {
  enabled = true

  origin {
    domain_name = "company-dev-assets.s3.amazonaws.com"
    origin_id   = "assets"
  }

  default_cache_behavior {
    target_origin_id       = "assets"
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD"]
    cached_methods         = ["GET", "HEAD"]
  }
}

resource "aws_vpn_connection" "main" {
  customer_gateway_id = "cgw-12345678"
  transit_gateway_id  = "tgw-12345678"
  type                = "ipsec.1"
}

resource "aws_route53_zone" "public" {
  name = "example.com"
}

resource "aws_wafv2_web_acl" "main" {
  name  = "company-dev-web-acl"
  scope = "REGIONAL"

  default_action {
    allow {}
  }

  rule {
    name     = "AWSManagedRulesCommonRuleSet"
    priority = 1
  }
}

resource "aws_elasticache_cluster" "memcached" {
  cluster_id       = "company-dev-memcached"
  engine           = "memcached"
  node_type        = "cache.t3.micro"
  num_cache_nodes  = 2
}

resource "aws_elasticache_replication_group" "redis" {
  replication_group_id = "company-dev-redis"
  engine               = "redis"
  node_type            = "cache.t3.small"
  num_node_groups      = 1
  replicas_per_node_group = 1
}
