terraform {
  required_version = "~> 1.13.14"

  backend "local" {
    path = "/var/lib/labctl/tofu/terraform.tfstate"
  }

  required_providers {
    incus = {
      source  = "lxc/incus"
      version = "1.2.1"
    }
  }
}
