# Ops Brain

A company sells things online. Its information is scattered across messy files: orders, sellers, deliveries. Nobody can quickly answer: **"Which orders will probably arrive late, and what should we do about it?"**

We build a small system, called **Ops Brain**, that does four things:

1. **Cleans up the mess.** It turns scattered, inconsistent files into one set of reliable tables. If a file changes shape unexpectedly, the system notices and stops instead of quietly giving wrong answers.
2. **Predicts which orders will be late.** For each order still on its way, it estimates the chance of being late (for example 70%). We also check that "70%" really means 70%.
3. **Lets a manager ask questions in plain English.** An AI assistant answers using safe, pre-built tools, never from its own memory.
4. **Suggests actions, but never acts alone.** The AI can propose "contact this seller", but a human must approve. Every step is recorded in a tamper-evident log.

Details (business rules, decisions, design) are in the `docs/` folder.
