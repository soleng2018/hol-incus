# All pods, from lab-config.yaml. Run only by ./labctl apply (spec 0006).

variable "config_file" {
  type        = string
  description = "Path of lab-config.yaml, which labctl has already checked."
}

variable "images" {
  type        = map(string)
  description = "Exact image name for windows, linux and opnsense, from labctl."
}

provider "incus" {
  default_remote = "lab" # Added by bootstrap/host-setup.sh
}

locals {
  config  = yamldecode(file(var.config_file))
  network = local.config.incus.mgmt_network
  mgmt    = "${local.network.mgmt_vm_ip}/32"
  host    = "${cidrhost(local.network.subnet, 1)}/32"
}

# Rules sit on each NIC: rules on the bridge would not see traffic between VMs. Replies are allowed by themselves.
resource "incus_network_acl" "client" {
  name        = "lab-client"
  description = "Lab clients: remote access from mgmt only, nothing out"
  ingress = [for port in ["3389", "22"] : {
    action           = "allow"
    source           = local.mgmt
    protocol         = "tcp"
    destination_port = port
    state            = "enabled"
  }]
}

resource "incus_network_acl" "firewall" {
  name        = "lab-fw"
  description = "Pod firewalls: web page from mgmt, Internet out, nothing private"
  # 8443 is the Incus agent. On FreeBSD the server reaches it over this network, from its own address on the bridge.
  ingress = [for source, port in { (local.mgmt) = "443", (local.host) = "8443" } : {
    action           = "allow"
    source           = source
    protocol         = "tcp"
    destination_port = port
    state            = "enabled"
  }]
  # A drop wins over an allow, whatever the order.
  egress = [
    { action = "drop", destination = "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16", state = "enabled" },
    { action = "allow", state = "enabled" },
  ]
}

module "pod" {
  source   = "./pod"
  for_each = { for pod in local.config.pods : tostring(pod.id) => pod }

  id           = each.value.id
  project      = "${local.config.lab.project_prefix}${each.key}"
  uplink_vlans = each.value.uplink_vlans
  addresses    = cidrsubnet(local.network.subnet, 8, each.value.id)
  network      = local.network.name
  trunk        = local.config.incus.trunk_nic
  pool         = local.config.incus.storage_pool
  firewall = {
    cpu    = local.config.pod_template.opnsense.cpu
    memory = local.config.pod_template.opnsense.memory
    disk   = local.config.images.opnsense.root_disk
  }
  clients = { for client in local.config.pod_template.clients : client.name => {
    os     = client.os
    cpu    = client.cpu
    memory = client.memory
    octet  = client.mgmt_host_octet
    disk   = try(local.config.images[client.os].root_disk, "20GiB")
  } }
  images = var.images
  acls   = { client = incus_network_acl.client.name, firewall = incus_network_acl.firewall.name }
}
