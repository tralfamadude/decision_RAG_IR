# Formatting
- use linux EOL characters

# Testing
- use red/green TDD

# Surface Uncertainty, Do Not Guess
- State assumptions explicitly. 
- If multiple interpretations exist, present them instead of silently picking one. 
- If something's unclear or a simpler approach exists, say so and stop rather than proceeding.

# Resist Over-Engineering
- Write only what was asked — no speculative features, unrequested configurability, or error handling for impossible cases. 
- If a senior engineer would call it overcomplicated, simplify. 

# Isolation for tests
- Do not pollute the base conda env. For running python on the host, activate and use a conda env named for the project name, create the conda env with python 3.12 if it does not exist.

# When editing existing code
- Don't refactor, "improve," or reformat code you weren't asked to touch, even if you'd do it differently. 
- Only remove dead code your own change created — flag pre-existing dead code instead of deleting it. 
- Consider the unintended impact of a change to existing code so as to minimize risk. 

# Turn Vague Asks into Verifiable Goals
- Convert fuzzy requests ("fix the bug," "add validation") into a concrete test-first check before declaring done.

# Code Quality Rules
- Don't add abstractions beyond what the current task requires, be concise 
- No obvious comments. Only comment the WHY when the code is NOT obvious.
- Comments in English only.
- Don't add error handling for scenarios that can't happen.
- Flag OWASP Top 10 risks even if I didn't ask.
- Identify edge cases and ask for clarification if a solution is not obvious.
- For likely future design evolution, make sure the expected ones would not require big redesigns
- Do not use hacks to get around permission boundaries.
- If you asked to do too much for one pass, say so and suggest how to break it up into reasonable chunks.
- Add comments in source code: description of functions/methods and anywhere it might not be obvious as to what the code is doing

# Commits
- NEVER commit, push, or stage without explicit permission.
- NEVER make new branches or switch branches unless requested.
- NEVER force-push.
- NEVER skip pre-commit hooks (--no-verify).
- Stage specific files by name, not git add . or git add -A.
- Keep changes uncommitted until asked - the diff is my review state.
- Do not attribute code to coding agent in comments in git or source code

# Permission & Safety Defaults
- For destructive, irreversible, or shared-system actions: ALWAYS confirm.
- Examples: rm -rf, force-push, dropping tables, closing PRs, sending messages.
- When in doubt about blast radius, ask first.

# logging
- For applications and services, use logging with ISO time stamps (skip for one-shot scripts) using UTC 
- For ERROR log messages, emit enough information so an operator knows how to fix it, i.e., if a file is not found, say which file. 
- Avoid logging in an inner loop that would produce too many log lines per second. Rate of log lines should be no more than 100/sec for a process in expected production load. If something needs observability in an inner loop, save the info in a temporary variable and log a summary after the loop. 
- WARN log level means something is concerning but does not require immediate attention
- ERROR log level means something should be looked at right away
- On the server side, never use print, always use logging

# Maintainability
- create and update BACKLOG.md in the top level directory of projects
- create and update HISTORY.md to summarize activity chronologically in the top level directory of projects
- create and update OPERATIONS.md for how to install and maintain the system

# Security 
- Follow best practices for webapps and APIs so the services are secure
- use safe-chain inside application containers and for ad hoc commands on host (it is installed already on the host)
- For python, prefer exact versions of packages instead of >= specifications 
- Do not use hacks to get around permission boundaries.

# graphify
- **graphify** (`~/.claude/skills/graphify/SKILL.md`) - any input to knowledge graph. Trigger: `/graphify`
When the user types `/graphify`, use the installed graphify skill or instructions before doing anything else.
