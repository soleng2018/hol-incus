# 03 — Official Resources, OpenTofu Provider & MCP Servers

## 1. Official Documentation & APIs
- **IncusOS Docs:** https://linuxcontainers.org/incus-os/docs/main/
- **Incus Main Docs:** https://linuxcontainers.org/incus/docs/main/
- **Incus REST API & OpenAPI Spec:** https://linuxcontainers.org/incus/docs/main/rest-api-spec/
  - `GET /1.0/resources` (USB bus/dev; MACs only when the host has a driver)
  - `GET /1.0/instances/{name}/state?project={pod}` (`network.*.hwaddr`: dongle MAC as seen by the guest)
  - `POST /1.0/instances/{name}/snapshots?project={pod}` & `PUT /1.0/instances/{name}?project={pod}` (`restore: "golden"`)
- **Incus bridged NICs & Network ACLs:** https://linuxcontainers.org/incus/docs/main/reference/devices_nic/ | https://linuxcontainers.org/incus/docs/main/howto/network_acls/
- **OpenTofu Incus Provider (`lxc/incus`):** https://registry.terraform.io/providers/lxc/incus/latest/docs
- **Distrobuilder (Windows Unattended ISO Repack):** https://linuxcontainers.org/distrobuilder/docs/main/
- **OPNsense Bootstrap & API:** https://docs.opnsense.org/development/api.html
- **Cloudflare browser RDP:** https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/use-cases/rdp/rdp-browser/

## 2. MCP Servers (For AI Agent Development & Ops Verification)
- **`androsmeda/incus-mcp` (Recommended):** https://glama.ai/mcp/servers/androsmeda/incus-mcp — Official Go client with read-only inspection (`incus_instances`, `incus_get`) and two-step plan/apply critical gates (`incus_plan_critical` / `incus_apply_critical`).
- **`fredmj/incus-mcp-server`:** https://github.com/fredmj/incus-mcp-server — Lightweight Go MCP server reusing `~/.config/incus/config.yml`.
