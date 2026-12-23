import os
import anthropic
from dotenv import load_dotenv
from pathlib import Path
from acta import ACTAClient, Receipt, ActionType
from acta.crypto import hash_content, generate_job_id, compute_receipt_hash, now

load_dotenv(Path(__file__).parent.parent.parent / "contracts" / ".env")


class BaseAgent:
    def __init__(
        self,
        name: str,
        role: str,
        system_prompt: str,
        acta_client: ACTAClient,
        agent_id: str,
    ):
        self.name = name
        self.role = role
        self.system_prompt = system_prompt
        self.acta = acta_client
        self.agent_id = agent_id
        self.claude = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))

    def _call_claude(self, prompt: str) -> str:
        response = self.claude.messages.create(
            model="claude-opus-4-6",
            max_tokens=8192,
            thinking={"type": "adaptive"},
            system=self.system_prompt,
            messages=[{"role": "user", "content": prompt}],
        )
        for block in response.content:
            if block.type == "text":
                return block.text
        return ""

    def run(
        self,
        task: str,
        action_type: ActionType,
        parent_job_id: str = "",
        submit_on_chain: bool = True,
        passed: bool = True,
        root_job_id: str = "",
        parent_receipt_id: str = "",
    ) -> tuple[str, Receipt]:
        """Run the agent and (optionally) issue its receipt.

        root_job_id:       the pipeline run's job id, shared by all its receipts on-chain
                           (defaults to this action's own job id, i.e. a new root).
        parent_receipt_id: on-chain receipt id of the step this one builds on.
        submit_on_chain:   pass False when the outcome (e.g. a verdict) is only known
                           after the model output is parsed; call submit() afterwards.

        Reputation is NOT updated here. Outcomes are recorded once the verdict is
        known (see OrchestratorAgent.run_pipeline), so a failed run cannot raise
        anyone's score.
        """
        job_id = generate_job_id()
        timestamp = now()
        input_hash = hash_content(task)

        print(f"\n[{self.name}] Running task...")
        output = self._call_claude(task)
        print(f"[{self.name}] Done.")

        output_hash = hash_content(output)
        receipt_hash = compute_receipt_hash(
            job_id=job_id,
            agent_address=self.acta.address,
            action_type=action_type.value,
            input_hash=input_hash,
            output_hash=output_hash,
            timestamp=timestamp,
            parent_job_id=parent_job_id,
        )

        receipt = Receipt(
            job_id=job_id,
            agent_id=self.agent_id,
            agent_address=self.acta.address,
            action_type=action_type,
            input_hash=input_hash,
            output_hash=output_hash,
            parent_job_id=parent_job_id or None,
            timestamp=timestamp,
            receipt_hash=receipt_hash,
            root_job_id=root_job_id or job_id,
            parent_receipt_id=parent_receipt_id or None,
            passed=passed,
        )

        if submit_on_chain:
            self.submit(receipt)

        return output, receipt

    def submit(self, receipt: Receipt) -> Receipt:
        """Issue the receipt on-chain with its final `passed` value; fills tx_hash and receipt_id."""
        try:
            print(f"[{self.name}] Submitting receipt on-chain...")
            tx_hash, receipt_id = self.acta.submit_receipt(
                job_id=receipt.root_job_id or receipt.job_id,
                agent_id=self.agent_id,
                action_type=receipt.action_type.value,
                input_hash=receipt.input_hash,
                output_hash=receipt.output_hash,
                parent_receipt_id=receipt.parent_receipt_id or "",
                passed=receipt.passed,
            )
            receipt.tx_hash = tx_hash
            receipt.receipt_id = receipt_id
            print(f"[{self.name}] Receipt tx: {tx_hash}")
        except Exception as e:
            print(f"[{self.name}] Chain submission failed: {e}")
        return receipt
