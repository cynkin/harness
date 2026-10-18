"""cuse-hands: the gate any LLM's actions on the PC go through (docs/designs/hands.md).

risk.judge / risk.for_write sort an action into read, risky or high;
consent.ask gets the person's yes for risky (the panel) and high (the panel,
then Windows Hello).
"""
