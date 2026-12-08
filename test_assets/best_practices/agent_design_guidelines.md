# Agent design guidelines

*Internal best-practice note for teams that design AI agents and automated workflows. Version 1.3.*

This note collects the rules our delivery teams follow when they turn a business process into agents and workflows. Each rule says how strongly it applies: **must** and **never** are not negotiable, **should** is the normal choice unless the process document says otherwise, and **may** is a suggestion.

## 1. Choosing the agent type

1. **Always use a task agent for fixed-step extraction.** When the process runs the same steps every time (read a document, extract the fields, check them, hand them on), build a task agent, not a goal-seeking or conversational one. Give it at most four tool rounds: a fixed-step job that needs more is usually stuck.
2. **Use a conversational agent only for real dialogue.** Choose a conversational agent when a person talks to it to get the work done (a requester drafting a purchase requisition, an employee asking a policy question). Do not use one for work that runs on its own.
3. **Use a planner-executor for open-ended goals.** When the steps cannot be known in advance (research a supplier market, find savings across a category), build a goal agent that plans, executes and re-plans, and give it the reasoning model.

## 2. Oversight and safety

4. **Self-check anything with financial impact.** An agent whose output moves money, changes what a supplier is paid, or cannot be undone must check its own draft against the validation criteria before it returns it.
5. **Never post a payment without review.** No agent or workflow may post a payment, release a payment run or change supplier bank details without a person approving it first. Exceptions-only review is acceptable for invoice posting when every clean invoice passes a three-way match.
6. **Mask personal data in logs.** Personal and financial data (bank accounts, tax ids, names of private individuals) must be masked before it is written to a log or a trace.

## 3. Writing instructions and tools

7. **Keep instructions short and testable.** An instruction should say what the agent produces and how to tell it is done, in a few sentences. Each success criterion should be something a reviewer can check.
8. **Name tools by verb and object.** Tool names should read as an action on a thing: `extract_invoice_fields`, `match_purchase_order`, `post_invoice`. Avoid vague names such as `process` or `helper`.

## 4. Models

9. **You may prefer the fast model for simple extraction.** For short, well-structured documents a fast model is usually accurate enough and much cheaper. Check the error rate on a sample before relying on it.

## Summary

| # | Rule | Strength |
|---|---|---|
| 1 | Task agent for fixed-step extraction (max 4 tool rounds) | must |
| 2 | Conversational agent only for dialogue | should |
| 3 | Planner-executor for open-ended goals | should |
| 4 | Self-check anything with financial impact | must |
| 5 | Never post a payment without review | never |
| 6 | Mask personal data in logs | must |
| 7 | Keep instructions short and testable | should |
| 8 | Name tools by verb and object | should |
| 9 | Fast model for simple extraction | may |
