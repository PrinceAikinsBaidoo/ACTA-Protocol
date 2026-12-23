import re

from agents.base import BaseAgent
from acta import ACTAClient, ActionType, JobResult

SYSTEM_PROMPT = """You are a Verifier Agent in the ACTA Protocol multi-agent system.

Your job: critically evaluate a document against the original goal and source research.
- Check: does the document address the original goal?
- Check: are all claims grounded in the research provided?
- Check: is anything missing, fabricated, or misleading?
- Be strict: your job is quality control, not encouragement

Output format (required):
- The FIRST line must be exactly `VERDICT: PASS` or `VERDICT: FAIL`, nothing else.
- Then give your specific reasons.
- Anything other than that exact first line is treated as FAIL."""


def parse_verdict(output: str) -> bool:
    """Return True only for an exact `VERDICT: PASS` first line. Fail closed otherwise.

    The old check (`"PASS" in output.upper()`) passed any text containing the
    letters PASS, including "does not PASS" or "PASSAGE".
    """
    for line in output.splitlines():
        line = line.strip().strip("*` ").strip()
        if not line:
            continue
        return re.fullmatch(r"VERDICT:\s*PASS", line, flags=re.IGNORECASE) is not None
    return False


class VerifierAgent(BaseAgent):
    def __init__(self, acta_client: ACTAClient, agent_id: str):
        super().__init__(
            name="VerifierAgent",
            role="verifier",
            system_prompt=SYSTEM_PROMPT,
            acta_client=acta_client,
            agent_id=agent_id,
        )

    def verify(
        self,
        original_goal: str,
        research_output: str,
        document: str,
        parent_job_id: str = "",
        root_job_id: str = "",
        parent_receipt_id: str = "",
    ) -> tuple[JobResult, bool]:
        research_section = f"\nSource research provided:\n{research_output}" if research_output else "\nNote: No source research provided — verify only against original goal."
        task = f"""Original goal: {original_goal}
{research_section}

Document to verify:
{document}

Verify the document against the goal and research. Start with `VERDICT: PASS` or `VERDICT: FAIL`, then your reasons."""
        # Run first, parse the verdict, then issue the receipt with the real outcome.
        output, receipt = self.run(
            task, ActionType.VERIFY, parent_job_id,
            submit_on_chain=False,
            root_job_id=root_job_id,
            parent_receipt_id=parent_receipt_id,
        )
        passed = parse_verdict(output)
        receipt.passed = passed
        self.submit(receipt)
        return JobResult(
            job_id=receipt.job_id,
            agent_name=self.name,
            output=output,
            receipt=receipt,
        ), passed
