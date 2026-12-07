---
name: summarise
description: Use when the user asks what the current work is about - "summarise", "what are we working on", "explain what we're doing", "explain this simply", "remind me what this is for", "I'm lost". Explains the work in under 200 words with one concrete example, where it stands and what is next. Read only. Not a log of what changed while they were away.
---

# Summarise

Explain and summarise what we are working on. Be concise, use examples, explain
simply. The reader wants to understand the work, not audit it.

If the user names a topic ("/summarise the cache fix"), cover only that.

## Where to look

Use this conversation first. If it says little (a fresh session), read the
branch name, `git log`, `git status`, the diff against the PR's base branch,
and any plan or spec they touch. With no PR, diff against the repository's
default branch. In a stack, the base is the stage below, so the diff shows only
this stage's work. Check PR or CI state before stating it. If there is
still no clear task, say so instead of guessing.

Read only. Reply in chat, and write no file.

## The reply

Under 200 words, in this order:

1. **What and why**: one or two sentences a newcomer would follow.
2. **Example**: one concrete before and after. Use a real case from the work.
   If you have to make one up, say "for example, suppose".
3. **Where we are**: done, in progress, and not verified, a few lines at most.
4. **Next**: one line, including anything that needs the user.

## Explain simply

- Use everyday words. If a project term is needed, explain it in the same
  sentence. Otherwise leave it out.
- Say what a thing does before its name, path or number.
- Cut history, rejected options and full task lists.

Bad: "The runner requests 7 CPU, so one Ask review leaves the spare Pending."

Good: "Each review reserves almost a whole server. For example, when one review
is running, the next has nowhere to run and waits."
