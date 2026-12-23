"""
End-to-end check of the ACTA fixes against a local Hardhat node.
Claude and the paid search are stubbed; contracts, client and agents are real.

Usage (from the repo root):
    cd contracts && npx hardhat compile && npx hardhat node      # terminal 1
    python agent/tests/e2e_local.py                             # terminal 2

Never point this at a real network: it uses Hardhat's public dev keys.
"""
import json
import os
import sys
from pathlib import Path

REPO = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
ART = REPO / "contracts" / "artifacts" / "src"

# Hardhat's published default dev accounts (local test chain only).
DEV_KEY_0 = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
DEV_KEY_1 = "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d"

from web3 import Web3
w3 = Web3(Web3.HTTPProvider("http://127.0.0.1:8545"))
assert w3.is_connected(), "Hardhat node not reachable"
acct = w3.eth.account.from_key(DEV_KEY_0)


def art(name):
    return json.loads((ART / f"{name}.sol" / f"{name}.json").read_text())


def deploy(name, *args):
    a = art(name)
    c = w3.eth.contract(abi=a["abi"], bytecode=a["bytecode"])
    tx = c.constructor(*args).build_transaction({"from": acct.address, "nonce": w3.eth.get_transaction_count(acct.address)})
    r = w3.eth.wait_for_transaction_receipt(w3.eth.send_raw_transaction(acct.sign_transaction(tx).raw_transaction))
    return r.contractAddress


agent_reg = deploy("AgentRegistry")
receipt_reg = deploy("ReceiptRegistry", agent_reg)
rep = deploy("ReputationEngine", receipt_reg)

os.environ.update({
    "BASE_SEPOLIA_RPC": "http://127.0.0.1:8545",
    "PRIVATE_KEY": DEV_KEY_0,
    "AGENT_REGISTRY_ADDRESS": agent_reg,
    "RECEIPT_REGISTRY_ADDRESS": receipt_reg,
    "REPUTATION_ENGINE_ADDRESS": rep,
    "ANTHROPIC_API_KEY": "stub",
})

sys.path.insert(0, str(REPO / "agent"))
import agents.base as base_mod
import agents.research as research_mod
from acta import ACTAClient
from acta.client import _id_bytes
from agents.research import ResearchAgent
from agents.writer import WriterAgent
from agents.verifier import VerifierAgent, parse_verdict
from agents.orchestrator import OrchestratorAgent

failures = 0


def check(name, cond, detail=""):
    global failures
    print(f"{'PASS' if cond else 'FAIL'}  {name}{'  (' + str(detail) + ')' if detail else ''}")
    failures += 0 if cond else 1


# Stub the paid search so no npx / payment happens.
research_mod.exa_search = lambda q, num_results=5: {"query": q, "results": [{"title": "T", "url": "https://example.org", "text": "fact"}], "cost_usd": 0.01, "num_results": 1}

VERIFIER_REPLY = {"text": ""}
captured_prompts = []


def fake_claude(self, prompt):
    captured_prompts.append((self.name, prompt))
    if self.name == "OrchestratorAgent":
        return "RESEARCH_TOPIC: solar panels\nWRITING_GOAL: short brief"
    if self.name == "VerifierAgent":
        return VERIFIER_REPLY["text"]
    return f"{self.name} output"


base_mod.BaseAgent._call_claude = fake_claude

acta = ACTAClient()
ids = {}
for n in ["OrchestratorAgent", "ResearchAgent", "WriterAgent", "VerifierAgent"]:
    ids[n] = acta.register_agent(n, "claude-opus-4-6", "cap", "claude-code")
    acta.initialize_agent_reputation(ids[n])

research = ResearchAgent(acta, ids["ResearchAgent"])
writer = WriterAgent(acta, ids["WriterAgent"])
verifier = VerifierAgent(acta, ids["VerifierAgent"])
orch = OrchestratorAgent(acta, ids["OrchestratorAgent"], research, writer, verifier)


def score(n):
    return acta.get_reputation(ids[n])["score"]


def run(verifier_text, goal="Write about solar panels. Do not mention brand X."):
    VERIFIER_REPLY["text"] = verifier_text
    captured_prompts.clear()
    return orch.run_pipeline(goal)


# ── Run 1: explicit FAIL ───────────────────────────────────────────────────
res = run("VERDICT: FAIL\nClaims not grounded.")
ver = res.sub_results[2].receipt
chain = acta.receipts.functions.traceChain(bytes.fromhex(ver.receipt_id[2:])).call()
trail = acta.receipts.functions.getJobAuditTrail(_id_bytes(res.receipt.root_job_id)).call()
onchain_ver = acta.receipts.functions.getReceipt(bytes.fromhex(ver.receipt_id[2:])).call()
check("FAIL verdict recorded on-chain as passed=false", onchain_ver[9] is False)
check("traceChain from verifier reaches the plan (4 hops)", len(chain) == 4, len(chain))
check("job audit trail holds the whole run (plan, payment, research, writer, verifier)", len(trail) == 5, len(trail))
check("writer penalised on FAIL (500 -> 480)", score("WriterAgent") == 480, score("WriterAgent"))
check("verifier, research, orchestrator unchanged", all(score(n) == 500 for n in ["VerifierAgent", "ResearchAgent", "OrchestratorAgent"]),
      {n: score(n) for n in ids})
writer_prompt = next(p for n, p in captured_prompts if n == "WriterAgent")
check("writer sees the human goal verbatim", "Do not mention brand X." in writer_prompt)

# ── Run 2: the old substring bug ("does not PASS") ─────────────────────────
res2 = run("The document does not PASS review: it invents sources.")
check("'does not PASS' is treated as FAIL", res2.output.startswith("[VERIFICATION FAILED]"))
check("writer penalised again (480 -> 460)", score("WriterAgent") == 460, score("WriterAgent"))

# ── Run 3: PASS ────────────────────────────────────────────────────────────
res3 = run("**VERDICT: PASS**\nGrounded and complete.")
ver3 = res3.sub_results[2].receipt
onchain3 = acta.receipts.functions.getReceipt(bytes.fromhex(ver3.receipt_id[2:])).call()
check("PASS verdict recorded on-chain as passed=true", onchain3[9] is True)
check("writer rewarded on PASS (460 -> 470)", score("WriterAgent") == 470, score("WriterAgent"))

# ── Unit checks ────────────────────────────────────────────────────────────
check("parse_verdict rejects 'PASSAGE'", parse_verdict("PASSAGE looks fine") is False)
check("parse_verdict rejects missing verdict", parse_verdict("") is False)
lead0 = "0x0abc" + "1" * 60
check("_id_bytes keeps a leading zero", _id_bytes(lead0).hex() == lead0[2:])

# ── A non-owner cannot forge a receipt for a registered agent ──────────────
stranger = w3.eth.account.from_key(DEV_KEY_1)
rr = w3.eth.contract(address=receipt_reg, abi=art("ReceiptRegistry")["abi"])
try:
    rr.functions.issueReceipt(b"\x01" * 32, b"\x00" * 32, _id_bytes(ids["WriterAgent"]), 4, b"\x02" * 32, b"\x03" * 32, "", True).call({"from": stranger.address})
    check("stranger cannot forge a 'passed' receipt", False)
except Exception as e:
    check("stranger cannot forge a 'passed' receipt", "NotAgentOwner" in str(e) or "revert" in str(e).lower(), type(e).__name__)

print("\nAll checks passed." if failures == 0 else f"\n{failures} check(s) failed.")
sys.exit(1 if failures else 0)
