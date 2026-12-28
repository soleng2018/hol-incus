# IncusOS Remote Lab - Spec-Driven Development Repository (v3)

Specifications, golden-image assets and validation scripts for a multi-pod Nile networking lab on **IncusOS**, built with **OpenTofu + Python** and driven by `./labctl`.

## Start here
You need Node.js (for the skills), OpenTofu, `uv` (it installs Python 3.14 for you), and access from this machine to IncusOS (`docs/05-validation.md`, "Setup").

1. In this folder:
   ```bash
   git init && git add -A && git commit -m "Lab specs"
   npx skills@latest add jsmastery-pro/skills -a claude-code
   ```
2. Start Claude Code in this folder (restart it if it was open). It reads `AGENTS.md` by itself.
3. Create the empty project: `/develop stack and architecture`
4. Run the validation gate, with your own remote name:

   > /develop validation gate. My IncusOS remote is `labserver`. Run the checks that need no hardware first, then ask me before touching any dongle, VLAN or host setting. When finished, summarise the results and stop.

5. After you have reviewed the results, do each remaining feature in `docs/scope/scope.md` in order:

   | Command | What it does |
   | :--- | :--- |
   | `/develop <feature>` | Builds it from its spec |
   | `/check verify <feature>` | Runs its acceptance checks on the real lab |
   | `/test <feature>` | Writes automated tests for the Python code |
   | `/check review`, `/document` | Only for the features marked GA |

   Use `/clear` between features. The files hold the progress.

You can skip `/scope`, `/architect` and `/audit`: their output is already here. Use `/architect <feature>: <change>` when you want to change a design.

**Without the skills,** the same files work with plain prompts: "Build feature 3 from its spec, then run its `verify.md`."

| Path | Contents |
| :--- | :--- |
| `AGENTS.md`, `CLAUDE.md` | Rules for Claude Code. `CLAUDE.md` only points to `AGENTS.md` |
| `docs/scope/scope.md` | The plan: features in order, and progress |
| `CHANGELOG.md` | What changed from v2 and why |
| `lab-config.yaml.example` | The one file that drives everything |
| `docs/01-requirements.md` | Requirements |
| `docs/02-architecture.md` | Topology, wired 802.1X, uplinks, service addresses |
| `docs/03-resources-and-mcp.md` | Upstream documentation and MCP servers |
| `docs/04-lab-guide-firewall.md` | **Student lab guide**: delay, loss, policy, the bob scenario |
| `docs/05-validation.md` | How to test the design on your server |
| `docs/specs/NNNN-*/index.md` | What to build, one folder per feature |
| `docs/specs/NNNN-*/rationale.md` | Why it was designed that way |
| `docs/specs/NNNN-*/verify.md` | End to end acceptance checks |
| `test-preferences.json` | Tells `/test` to use pytest |
| `validation/*.sh` | Validation scripts |
| `golden/opnsense/shaper-packet-loss.patch` | Adds Packet loss (%) to the OPNsense UI |
| `golden/windows/*.ps1` | Keeps lab traffic off the management NIC, and checks it |
| `golden/radius/` | Nile dictionary, for reference |
| `bootstrap/host-setup.sh` | Prepares the server and creates the `mgmt` VM |
| `bootstrap/push.sh` | Copies the code and `lab-config.yaml` to `mgmt` |
| `bootstrap/mgmt-cloud-init.yaml` | Sets up the inside of the `mgmt` VM |
