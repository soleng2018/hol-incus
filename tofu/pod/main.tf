# One student pod: a project with a firewall VM, its client VMs and one USB profile per client.

terraform {
  required_providers {
    incus = { source = "lxc/incus" }
  }
}

variable "id" { type = number }
variable "project" { type = string }
variable "uplink_vlans" { type = list(number) }
variable "addresses" { type = string }
variable "network" { type = string }
variable "trunk" { type = string }
variable "pool" { type = string }
variable "firewall" { type = object({ cpu = number, memory = string, disk = string }) }
variable "clients" {
  type = map(object({ os = string, cpu = number, memory = string, octet = number, disk = string }))
}
variable "images" { type = map(string) }
variable "acls" { type = object({ client = string, firewall = string }) }

locals {
  # A pod VM can neither pose as another one nor talk to it.
  guarded = {
    network                   = var.network
    "security.port_isolation" = "true"
    "security.mac_filtering"  = "true"
    "security.ipv4_filtering" = "true"
  }
  mac = format("02:4c:42:%02x:00", var.id)
}

resource "incus_project" "pod" {
  name        = var.project
  description = "Lab pod ${var.id}"
  config = {
    "features.images"   = "false"
    "features.networks" = "false" # Otherwise the pod cannot see the management network
    "features.profiles" = "true"
  }
}

resource "incus_instance" "firewall" {
  name     = "opnsense"
  project  = incus_project.pod.name
  type     = "virtual-machine"
  image    = var.images["opnsense"]
  profiles = []
  config = {
    "limits.cpu"          = tostring(var.firewall.cpu)
    "limits.memory"       = var.firewall.memory
    "security.secureboot" = "false"
    "boot.autostart"      = "true"
  }

  device {
    name       = "root"
    type       = "disk"
    properties = { path = "/", pool = var.pool, size = var.firewall.disk }
  }
  device {
    name = "eth0"
    type = "nic"
    properties = merge(local.guarded, {
      hwaddr          = "${local.mac}:00"
      "ipv4.address"  = cidrhost(var.addresses, 1)
      "security.acls" = var.acls.firewall
    })
  }
  # Fixed addresses keep the order of vtnet1, vtnet2... the same as the order of the uplinks.
  dynamic "device" {
    for_each = var.uplink_vlans
    content {
      name = "eth${device.key + 1}"
      type = "nic"
      properties = {
        nictype = "bridged"
        parent  = var.trunk
        vlan    = tostring(device.value)
        hwaddr  = format("%s:%02x", local.mac, device.key + 1)
      }
    }
  }

  # FreeBSD's Incus agent gets its settings from this disk.
  device {
    name       = "agent"
    type       = "disk"
    properties = { source = "agent:config" }
  }

  # A new image is for new VMs. labctl apply --full-rebuild replaces the running ones.
  lifecycle { ignore_changes = [image] }
}

# Only the USB watchdog edits these (spec 0008). On the VM itself, the dongle would be removed by every apply and reset.
resource "incus_profile" "usb" {
  for_each    = var.clients
  name        = "usb-${each.key}"
  project     = incus_project.pod.name
  description = "USB dongle of ${each.key}. Managed by the watchdog"
  lifecycle { ignore_changes = [device] }
}

resource "incus_instance" "client" {
  for_each = var.clients
  name     = each.key
  project  = incus_project.pod.name
  type     = "virtual-machine"
  image    = var.images[each.value.os]
  profiles = [incus_profile.usb[each.key].name]
  config = {
    "limits.cpu"     = tostring(each.value.cpu)
    "limits.memory"  = each.value.memory
    "boot.autostart" = "false" # The watchdog starts it, after giving it the right dongle
  }

  device {
    name       = "root"
    type       = "disk"
    properties = { path = "/", pool = var.pool, size = each.value.disk }
  }
  # The only network card. The lab connection is always a USB dongle.
  device {
    name = "eth0"
    type = "nic"
    # Windows works its static address out of this MAC (spec 0005). The server drops traffic from any other address.
    properties = merge(local.guarded, {
      hwaddr          = format("02:4c:42:%02x:01:%02x", var.id, each.value.octet)
      "ipv4.address"  = cidrhost(var.addresses, each.value.octet)
      "security.acls" = var.acls.client
    })
  }
  device {
    name       = "agent"
    type       = "disk"
    properties = { source = "agent:config" }
  }
  dynamic "device" {
    for_each = each.value.os == "windows" ? ["vtpm"] : []
    content {
      name       = device.value
      type       = "tpm"
      properties = {}
    }
  }

  lifecycle { ignore_changes = [image] }
}
