const { expect } = require("chai");
const { ethers } = require("hardhat");

describe("ReceiptRegistry", function () {
  let agents;
  let registry;
  let owner;
  let stranger;
  let AGENT_ID;   // orchestrator, owned by `owner`
  let AGENT_ID_2; // researcher, owned by `owner`

  const MOCK_JOB_ID      = ethers.id("job-001");
  const OTHER_JOB_ID     = ethers.id("job-002");
  const MOCK_INPUT_HASH  = ethers.id("input-data");
  const MOCK_OUTPUT_HASH = ethers.id("output-data");
  const ACTION_DELEGATION   = 0;
  const ACTION_VERIFICATION = 4;

  async function registerAgent(signer, name) {
    const tx = await agents.connect(signer).registerAgent(name, "claude-opus-4-6", "cap", "claude-code");
    const r = await tx.wait();
    const e = r.logs.find((l) => l.fragment && l.fragment.name === "AgentRegistered");
    return e.args.agentId;
  }

  async function issue(signer, jobId, parent, agentId, action = ACTION_DELEGATION, passed = true) {
    const tx = await registry
      .connect(signer)
      .issueReceipt(jobId, parent, agentId, action, MOCK_INPUT_HASH, MOCK_OUTPUT_HASH, "", passed);
    const r = await tx.wait();
    return r.logs.find((l) => l.fragment && l.fragment.name === "ReceiptIssued").args.receiptId;
  }

  beforeEach(async function () {
    [owner, stranger] = await ethers.getSigners();
    agents = await (await ethers.getContractFactory("AgentRegistry")).deploy();
    registry = await (await ethers.getContractFactory("ReceiptRegistry")).deploy(await agents.getAddress());
    AGENT_ID = await registerAgent(owner, "orchestrator.acta.eth");
    AGENT_ID_2 = await registerAgent(owner, "researcher.acta.eth");
  });

  describe("deployment", function () {
    it("rejects a zero AgentRegistry address", async function () {
      const Factory = await ethers.getContractFactory("ReceiptRegistry");
      await expect(Factory.deploy(ethers.ZeroAddress)).to.be.revertedWithCustomError(registry, "InvalidHash");
    });
  });

  describe("issueReceipt", function () {
    it("issues a receipt and emits an event", async function () {
      const tx = await registry.issueReceipt(
        MOCK_JOB_ID, ethers.ZeroHash, AGENT_ID, ACTION_DELEGATION,
        MOCK_INPUT_HASH, MOCK_OUTPUT_HASH, "ipfs://QmEncryptedCID", true
      );
      const receipt = await tx.wait();
      const event = receipt.logs.find((l) => l.fragment && l.fragment.name === "ReceiptIssued");
      expect(event).to.not.be.undefined;
      expect(event.args.jobId).to.equal(MOCK_JOB_ID);
      expect(event.args.agentId).to.equal(AGENT_ID);
    });

    it("stores correct receipt data", async function () {
      const tx = await registry.issueReceipt(
        MOCK_JOB_ID, ethers.ZeroHash, AGENT_ID, ACTION_DELEGATION,
        MOCK_INPUT_HASH, MOCK_OUTPUT_HASH, "ipfs://QmTest", true
      );
      const txReceipt = await tx.wait();
      const event = txReceipt.logs.find((l) => l.fragment && l.fragment.name === "ReceiptIssued");
      const stored = await registry.getReceipt(event.args.receiptId);
      expect(stored.jobId).to.equal(MOCK_JOB_ID);
      expect(stored.agentId).to.equal(AGENT_ID);
      expect(stored.inputHash).to.equal(MOCK_INPUT_HASH);
      expect(stored.outputHash).to.equal(MOCK_OUTPUT_HASH);
      expect(stored.encryptedCID).to.equal("ipfs://QmTest");
    });

    it("records a failed verification as passed = false", async function () {
      const id = await issue(owner, MOCK_JOB_ID, ethers.ZeroHash, AGENT_ID, ACTION_VERIFICATION, false);
      expect((await registry.getReceipt(id)).passed).to.equal(false);
    });

    it("reverts on zero jobId", async function () {
      await expect(
        registry.issueReceipt(
          ethers.ZeroHash, ethers.ZeroHash, AGENT_ID, ACTION_DELEGATION,
          MOCK_INPUT_HASH, MOCK_OUTPUT_HASH, "", false
        )
      ).to.be.revertedWithCustomError(registry, "InvalidHash");
    });
  });

  describe("access control", function () {
    it("rejects a receipt from an address that does not own the agent", async function () {
      await expect(issue(stranger, MOCK_JOB_ID, ethers.ZeroHash, AGENT_ID))
        .to.be.revertedWithCustomError(registry, "NotAgentOwner")
        .withArgs(AGENT_ID, stranger.address);
    });

    it("rejects a receipt for an unregistered agent", async function () {
      await expect(issue(owner, MOCK_JOB_ID, ethers.ZeroHash, ethers.id("ghost.acta.eth")))
        .to.be.revertedWithCustomError(agents, "AgentNotFound");
    });

    it("rejects a receipt for a deactivated agent", async function () {
      await agents.deactivateAgent(AGENT_ID);
      await expect(issue(owner, MOCK_JOB_ID, ethers.ZeroHash, AGENT_ID))
        .to.be.revertedWithCustomError(registry, "AgentInactive");
    });

    it("lets a stranger issue receipts only for an agent the stranger owns", async function () {
      const strangersAgent = await registerAgent(stranger, "stranger.acta.eth");
      const id = await issue(stranger, MOCK_JOB_ID, ethers.ZeroHash, strangersAgent);
      expect((await registry.getReceipt(id)).agentId).to.equal(strangersAgent);
    });
  });

  describe("parent links", function () {
    it("rejects a parent that is not an existing receipt", async function () {
      // e.g. a job UUID passed where a receipt id is expected (the old client bug)
      await expect(issue(owner, MOCK_JOB_ID, ethers.id("not-a-receipt"), AGENT_ID))
        .to.be.revertedWithCustomError(registry, "ParentNotFound");
    });

    it("rejects a parent from a different job", async function () {
      const root = await issue(owner, MOCK_JOB_ID, ethers.ZeroHash, AGENT_ID);
      await expect(issue(owner, OTHER_JOB_ID, root, AGENT_ID_2))
        .to.be.revertedWithCustomError(registry, "ParentJobMismatch");
    });
  });

  describe("getJobAuditTrail", function () {
    it("returns receipts in order for a job", async function () {
      const receiptId1 = await issue(owner, MOCK_JOB_ID, ethers.ZeroHash, AGENT_ID);
      await issue(owner, MOCK_JOB_ID, receiptId1, AGENT_ID_2);
      const trail = await registry.getJobAuditTrail(MOCK_JOB_ID);
      expect(trail.length).to.equal(2);
    });
  });

  describe("verifyOutput", function () {
    it("returns true when output hash matches", async function () {
      const receiptId = await issue(owner, MOCK_JOB_ID, ethers.ZeroHash, AGENT_ID);
      expect(await registry.verifyOutput(receiptId, MOCK_OUTPUT_HASH)).to.be.true;
    });

    it("returns false when output hash does not match (drift detected)", async function () {
      const receiptId = await issue(owner, MOCK_JOB_ID, ethers.ZeroHash, AGENT_ID);
      expect(await registry.verifyOutput(receiptId, ethers.id("different-output"))).to.be.false;
    });
  });

  describe("traceChain", function () {
    it("traces a three-step pipeline back to its root", async function () {
      const root = await issue(owner, MOCK_JOB_ID, ethers.ZeroHash, AGENT_ID);
      const research = await issue(owner, MOCK_JOB_ID, root, AGENT_ID_2);
      const verify = await issue(owner, MOCK_JOB_ID, research, AGENT_ID, ACTION_VERIFICATION, false);
      const chain = await registry.traceChain(verify);
      expect(chain).to.deep.equal([verify, research, root]);
    });
  });
});
