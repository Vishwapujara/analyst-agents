"""The rules layer (step 2.3): all the plain code around the agents, no model.

Four jobs:
  gatekeeper  stop work that shouldn't happen        classifier.py (early exit)
  briefing    give each agent what it needs           classifier.py + prompts.py
  inspector   check an agent's output before the      checks.py (the shape) +
              next one trusts it                      each agent's own lists
  adapter     reshape one agent's output into the     adapters.py (certain changes only;
              next one's input                        guesses go back to the agent)

All of it can be switched off (switch.py) to measure what it is worth (2.10).
"""
