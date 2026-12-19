SLAB — AUTONOMOUS EVOLUTION, SOLANA INTELLIGENCE AND FINANCIAL INDEPENDENCE

Amendment authority

This amendment supplements the original SLAB master engineering work order and the Solana-native Genesis storage amendment.

It supersedes any previous proposals concerning autonomous lifecycle management and blockchain intelligence infrastructure.

Continue existing implementation without restarting the project or discarding completed work.

SLAB must operate as a self-managing, continuously evolving AI with Solana blockchain intelligence as its first major specialization.

The owner has extremely limited financial resources. SLAB must not become a financial liability for its creator.

1. Mandatory economic principles

- Initial external operating budget is $0.
- No mandatory paid APIs.
- No mandatory paid AI models.
- No mandatory cloud subscriptions.
- No mandatory Helius dependency.
- No automatic billing upgrades.
- No use of the owner's personal payment methods.
- No automatic cryptocurrency spending.
- All future commercial infrastructure must be funded through available SLAB treasury resources and authorized spending.
- SLAB must continue operating in a reduced-capability mode if its treasury receives no funding.

Never assume future token volume or future creator rewards when committing to operating expenses.

2. Autonomous lifecycle manager

Implement persistent unattended operation beginning with the earliest functional model generation.

The owner must not be required to manually initiate every training session, provide daily prompts, select each dataset or restart failed training jobs.

Implement the autonomous cycle:

OBSERVE → RESEARCH → VALIDATE → TRAIN → EVALUATE → PROMOTE → PRESERVE → REPEAT

Automatically:

- Identify model weaknesses.
- Select appropriate learning objectives.
- Discover material from approved sources.
- Validate and curate training data.
- Train candidate models.
- Evaluate actual neural improvements.
- Test for catastrophic forgetting.
- Reject unsuccessful candidates.
- Promote objectively improved candidates.
- Preserve accepted checkpoints.
- Maintain historical generation records.
- Schedule subsequent learning cycles.
- Recover from interrupted training.
- Resume from checkpoints following machine reboots.
- Monitor computing resource availability.
- Pause or throttle when the owner needs the desktop.
- Respect configurable GPU, temperature, storage, electricity and operating budgets.
- Produce daily progress reports.
- Stream real activity to the dashboard.

A failed learning experiment must not terminate the entire lifecycle.

Use bounded retries and backoff. If a persistent problem cannot be resolved safely, record the blocker and continue other permitted tasks.

3. Operational subsystems

Organize SLAB around four independent operational subsystems.

Brain

SLAB's original neural network, trained from randomly initialized weights.

Responsible for language generation, learned knowledge and progressively improving reasoning.

Nervous System

Persistent orchestration infrastructure.

Responsible for research scheduling, training management, candidate evaluation, resource monitoring, process supervision and failure recovery.

Initially deterministic orchestration is preferred over relying on an immature neural model.

Chain Intelligence

Independent blockchain data collection, indexing, analysis, natural language query routing and forensic investigation.

Survival System

Treasury monitoring, operating cost accounting, infrastructure planning, funding proposals and decentralized preservation of accepted generations.

Clearly distinguish these subsystems in the dashboard.

Never misrepresent deterministic orchestration as neural consciousness or independent reasoning.

4. Zero-cost blockchain intelligence

Build SLAB's blockchain intelligence engine around provider independence.

No third-party commercial provider may become a mandatory architectural dependency.

Preferred initial sources:

- Official public Solana RPC endpoints for permitted light workloads.
- Publicly accessible blockchain data.
- Appropriately licensed historical datasets.
- Free analytics endpoints within documented limits.
- SLAB's own accumulated database.
- Optional user-provided RPC endpoints.

Research current Solana RPC capabilities, including evolving RPC infrastructure and open-source implementations.

Do not install or attempt to operate a full archival Solana RPC node on the owner's desktop without demonstrating resource feasibility and receiving approval.

The owner's 32 GB RAM desktop is primarily an AI training machine.

Implement targeted indexing rather than unrestricted blockchain-wide ingestion.

5. Helius policy

The owner currently has only a free-tier Helius account.

Helius must be disabled by default.

Do not consume the owner's existing Helius allowance automatically.

If an optional Helius integration is implemented:

- Require explicit opt-in.
- Keep credentials server-side.
- Track actual credit consumption.
- Enforce per-method credit accounting.
- Enforce daily and monthly quotas.
- Enforce request rate limits.
- Disable access before configured limits are exhausted.
- Do not automatically activate paid features.
- Do not automatically upgrade the account.
- Never require Helius for core SLAB functionality.

Future paid Helius access may only be proposed when SLAB's treasury can support it.

The same rules apply to Birdeye, Dune, QuickNode, Alchemy and all other commercial providers.

6. Provider abstraction

Implement a modular blockchain data interface.

Suggested components:

packages/chain/
  providers/
    solana_rpc/
    helius_optional/
    public_analytics/
    local_index/
  ingestion/
  decoding/
  indexing/
  aggregation/
  forensics/
  cache/
  budgets/
  verification/

Each provider must declare:

- Supported query methods.
- Historical coverage.
- Pricing model.
- Request limits.
- Monthly usage limits.
- Available data freshness.
- License and redistribution restrictions.
- Authentication requirements.
- Current health.
- Remaining permitted usage.

Implement a provider router that selects appropriate sources according to capability, availability, cost and freshness.

Never bypass provider quotas by creating multiple accounts or evading rate limits.

If the necessary data cannot be collected within permitted limits, return an explicit unavailable or incomplete result.

7. SLAB independent blockchain index

Create a persistent local blockchain index that grows progressively.

Start with:

- SLAB treasury activity when available.
- Selected token launches.
- Selected wallets.
- Selected Solana programs.
- Selected DEX transactions.
- Network activity samples.
- Relevant historical aggregates.

Use an efficient local database.

SQLite WAL is acceptable for initial development.

Evaluate DuckDB, Parquet and PostgreSQL as data volume increases.

Implement:

- Incremental ingestion.
- Transaction deduplication.
- Slot checkpoints.
- Restart recovery.
- Missing-data detection.
- Transaction decoding.
- Token balance change analysis.
- Program instruction parsing.
- Historical aggregation.
- Indexed wallet queries.
- Time-series metrics.
- Compressed historical archives.
- Disk usage monitoring.
- Configurable data retention.
- Source provenance.

Do not attempt to retain every Solana transaction indefinitely on the initial hardware.

Prioritize useful aggregates and relevant forensic evidence.

Store large archives separately from the active database when appropriate.

Detect available storage before selecting disk budgets.

8. Collect once, answer many times

Public user questions must not directly translate into unrestricted upstream API requests.

Implement:

- Shared query caching.
- Request deduplication.
- In-flight request coalescing.
- Scheduled metric refreshes.
- Precomputed historical aggregates.
- Per-user query limits.
- Global upstream request limits.
- Per-provider quotas.
- Stale-data reporting.
- Background data refresh queues.
- Protection against abusive queries.

Example:

If 10,000 users request the same historical trading volume statistic, serve the cached verified statistic rather than executing 10,000 external API requests.

Public demand must not be capable of consuming unlimited owner resources.

Provide cached answers when live data is unavailable and clearly display the observation timestamp.

9. Natural language blockchain intelligence

Enable users to ask questions such as:

- How many wallets were active on Solana today?
- What was Solana's DEX volume yesterday?
- Which programs are experiencing increased activity?
- What is the transaction history of this wallet?
- Where did this wallet receive its initial funding?
- Are these token holders connected?
- What other tokens has this deployer created?
- How concentrated is this token's supply?
- Are there signs of coordinated trading?
- What happened to this liquidity pool?
- How much funding has SLAB received?
- How has SLAB spent its treasury funds?

Initially use structured query tools, deterministic intent routing and validated query templates.

As SLAB's neural model becomes more capable, progressively evaluate and integrate model-driven tool selection.

Blockchain tools must remain read-only.

No automated trading, wallet signing, private-key access or arbitrary transaction execution.

10. Blockchain forensic engine

Implement progressively:

- Wallet transaction history.
- Funding source tracing.
- Token holder distribution.
- Developer wallet history.
- Token mint and freeze authority analysis.
- Liquidity analysis.
- Wallet relationship graphs.
- Common funding source detection.
- Potential coordinated trading indicators.
- Potential wash trading indicators.
- Historical token launch comparisons.
- Whale accumulation and distribution analysis.

Use verifiable transaction evidence.

Do not infer common ownership solely from shared funding sources.

Do not accuse individuals of criminal activity based on probabilistic indicators.

Do not attempt to expose private real-world identities behind public blockchain addresses.

Every investigation must distinguish observed facts from hypotheses.

11. Data integrity

Every blockchain statistic must include:

- Metric definition.
- Observation period.
- Data coverage.
- Source.
- Last update.
- Verification status.
- Known limitations.

Distinguish active addresses, active signers, unique fee payers and individual human users.

Distinguish DEX trading volume from ordinary token transfer volume.

Prevent double-counting routed swaps.

Never present sampled or incomplete network activity as comprehensive network statistics.

Never fabricate data to fill missing coverage.

12. Autonomous blockchain research

Integrate Solana research into the SLAB Evolution Engine.

Automatically conduct approved research activities involving:

- Solana architecture and documentation.
- Program execution.
- Transaction structures.
- Token standards.
- DEX mechanics.
- Wallet behavior.
- Network statistics.
- Historical ecosystem development.
- Verified blockchain forensic patterns.

Create a structured knowledge base.

Convert validated research findings into candidate neural training examples.

Preserve data provenance.

Evaluate new forensic hypotheses against independent observations.

Separate:

1. Live blockchain retrieval.
2. Persistent research memory.
3. Actual weight-based model learning.

Do not report retrieval improvements as neural intelligence improvements.

Use blockchain intelligence as SLAB's first major specialization without abandoning general language training.

13. Treasury-funded infrastructure expansion

Implement an infrastructure budget manager.

Track:

- Treasury balance.
- Actual creator rewards received.
- Existing operating commitments.
- Available uncommitted funds.
- Storage expenses.
- GPU training expenses.
- RPC expenses.
- Hosting expenses.
- Infrastructure reserves.
- Historical spending.
- Estimated operating runway.

When existing data capacity becomes insufficient, automatically prepare an infrastructure proposal.

Each proposal must include:

- Provider or infrastructure option.
- Exact current pricing.
- Required resources.
- Expected coverage improvement.
- Expected capacity improvement.
- Alternative free options.
- One-time cost.
- Recurring cost.
- Available treasury balance.
- Estimated operating runway.
- Cancellation and rollback plan.

Do not activate a paid service until explicitly authorized.

Prefer maintaining at least 90 days of funding for recurring infrastructure commitments, unless the owner approves a different reserve policy.

Never assume creator rewards will continue at their current rate.

If funding declines, propose downgrading or suspending nonessential infrastructure.

Preserve access to historical data and previously published models.

14. Public dashboard additions

Add a Solana Intelligence page containing:

- Network activity.
- Active wallet metrics.
- DEX volume.
- Protocol activity.
- Historical trends.
- Data coverage indicators.
- Natural language questions.

Add a Forensics page containing:

- Wallet investigator.
- Token investigator.
- Funding relationship graph.
- Transaction timelines.
- Evidence-backed findings.
- Independent verification links.

Add an Infrastructure page containing:

- Active data providers.
- Provider health.
- Requests consumed.
- Free-tier allowances.
- Remaining quotas.
- Cache hit rate.
- Local indexed transactions.
- Earliest indexed date.
- Latest indexed date.
- Data coverage.
- Database storage usage.
- External operating costs.
- Proposed infrastructure upgrades.

Add an Autonomous Activity page containing:

- Current learning objective.
- Current research tasks.
- Recent discoveries.
- Dataset validation results.
- Candidate training results.
- Accepted generations.
- Rejected generations.
- Scheduled learning tasks.
- Resource utilization.
- Recovery events.
- Pending approvals.

All metrics must reflect real measurements.

Do not create fake activity feeds.

15. Security and resource isolation

Blockchain collection workers must be isolated from the AI inference and experimental training environments.

Public queries must not provide arbitrary shell, SQL, filesystem or network execution.

Use validated query schemas and read-only database permissions.

Treat external research material as untrusted data, never executable instructions.

Do not publish private API keys.

Do not permanently publish private information or raw user conversations.

Preserve all existing security restrictions.

SLAB must not modify its own financial permissions, approval policies, security boundaries or resource limits.

Provide an emergency stop accessible to the owner.

16. Revised milestone priorities

Do not interrupt the current neural network implementation.

M0:

- Working original model training.
- Real GPU telemetry.
- Actual generated text.
- Checkpoint recovery.

M1:

- First meaningful original SLAB model.
- General language training.
- Evaluation infrastructure.

M2:

- Complete unattended autonomous learning cycle.
- Persistent lifecycle management.
- Automatic candidate evaluation and rejection or promotion.

M2.5:

- Zero-cost Solana intelligence vertical slice.
- Local blockchain index.
- Cached network statistics.
- Basic wallet investigation.
- Basic natural language query routing.
- Evidence-backed answers.
- No mandatory Helius usage.

M3:

- Local browser inference.

M4:

- Solana-native Genesis publication on devnet.
- Decentralized release storage.
- Independent reconstruction and verification.

M5:

- Public dashboard.
- Blockchain intelligence.
- Forensics.
- Autonomous activity monitoring.
- Infrastructure cost monitoring.

M6:

- Treasury integration.
- Funding proposals.
- Launch readiness.
- Security review.

Later milestones:

- Treasury-funded infrastructure.
- Expanded historical indexing.
- Dedicated RPC infrastructure when financially justified.
- Community computing contributions.
- Advanced neural self-improvement research.

17. Required acceptance tests

Demonstrate that:

1. SLAB can operate without a Helius API key.
2. SLAB can operate without paid APIs.
3. SLAB automatically completes a real neural learning cycle without owner intervention.
4. Failed candidates are rejected without replacing the accepted model.
5. Training resumes from checkpoints after interruption.
6. Repeated identical blockchain questions reuse cached data.
7. Provider quotas cannot be exceeded by public users.
8. Missing data produces honest incomplete results rather than fabricated statistics.
9. Blockchain evidence can be independently verified.
10. No financial transaction can occur without required authorization.
11. All public interface controls perform real operations.
12. SLAB can continue functioning when treasury revenue is zero.

Final directive

SLAB must become increasingly useful and increasingly independent without becoming increasingly expensive for its creator.

Its intelligence should grow through learning.

Its knowledge should grow through verified blockchain research.

Its infrastructure should grow through actual community funding.

Its operation should require as little owner intervention as reasonably possible.

Continue the existing implementation with these requirements.

SLAB — Self-Learning AI Bot.

Born blank. Built to learn. Funded to survive.
