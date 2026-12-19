"""SLAB autonomous lifecycle (Nervous System): deterministic orchestration of the learning cycle.

Subsystems here are deliberately deterministic — scheduling, data prep, training
launch, candidate evaluation and promote/reject are explicit policy, never the
neural model's own "reasoning".
"""