# Industry knowledge: test guide

Two end-to-end tests of the Industry knowledge feature. **Part A** (mortgage affordability) needs no third-party service. **Part B** (parametric weather claims) reads Open-Meteo and Frankfurter and posts to Slack.

The prompts below never contain a number from the packs. If a plan, the generated activity code or an agent's answer uses the packs' thresholds, formulas or reason codes, that can only have come from industry knowledge, which is what makes the test conclusive.

**Checked against the backend on 2026-12-08.** These results come from the backend's own functions on the seeded domain tree, with no model call:

- **Part A:** the pack imports 11 items (3 on Lending, 7 on Mortgages, 1 on Vehicle finance). A UK mortgage goal scoped to Mortgages selects the 9 real items (4 mandatory or prohibited) and drops both decoys. The expected outputs were computed with the pack's formulas.
- **Part B:** the pack imports 11 items (Claims 9, Insurance 1, Life insurance 1). An EU claims goal scoped to Claims selects 9 items (6 mandatory or prohibited) and drops both decoys; with no jurisdictions it selects 10, because the US rule appears. The amounts were computed with Decimal, half-up.

The model-driven parts (the plan, the generated code and the agent's answer) were not run for either part.

## Settings (Settings → Industry knowledge)

| Setting | Value for these tests | Why |
|---|---|---|
| `INDUSTRY_KNOWLEDGE_MODE` | `auto` | Planning and code generation read industry knowledge. |
| `INDUSTRY_JURISDICTIONS` | `UK` for part A, `EU` for part B | Drops the US decoy rule. Leave it empty once to see the decoy appear. |
| `INDUSTRY_CODE_ITEMS` | `8` | With the default 6, part A leaves the LTV formula out of code generation, and part B leaves out the settlement formula and the currency rule. |
| `INDUSTRY_INCLUDE_NARROWER` | `true` (default) | |
| `INDUSTRY_IN_CODEGEN` | `true` (default) | |

## Part A: mortgage affordability (no third-party services)

### A1. Upload the pack

1. Go to **Industry knowledge**, select **BFSI › Lending** in the tree, choose **Upload document** and pick `mortgage_affordability_pack.json`.
2. **Expect:**
   - "11 items created", all active;
   - Lending holds 3 items: annuity repayment formula, protected characteristics, money and percentage formats;
   - Mortgages holds 7: stressed rate, LTV, stressed DTI, decline rule, refer rule, reason codes, and the US qualified-mortgage decoy;
   - Vehicle finance holds 1: the balloon-payment decoy.

### A2. Planning preview

1. Open **Industry knowledge → Preview**. Use the goal *"Assess whether a UK residential mortgage application is affordable and decide to approve, refer or decline it"*, scoped to **BFSI › Lending › Mortgages**.
2. **Expect:**
   - 9 items: 4 marked MANDATORY or PROHIBITED (stressed rate, decline rule, reason codes, protected characteristics), plus the LTV, DTI and annuity formulas, the refer rule and the formats;
   - not shown: "Qualified mortgage 43% debt-to-income limit" (jurisdiction US) and "Balloon payment" (Vehicle finance is out of scope);
   - with `INDUSTRY_CODE_ITEMS=8`, the code items include "Loan-to-value ratio" and "Annuity repayment formula"; with 6 they do not.

### A3. Workflow prompt

> Build a workflow that takes a list of UK residential mortgage applications and, for each one, works out the stressed interest rate, the monthly repayment, the loan-to-value and debt-to-income ratios, and a decision of approve, refer or decline with the reason codes. Return one result per application.

**Expect:**

- The plan cites the industry items: the decision step names the mandatory decline rule and the fixed reason codes.
- The generated activity code contains the 3.00-point stress margin with the 7.00% floor, the annuity formula, the 95/45 decline thresholds, the 85/40 refer bands and the reason-code names. It never reads `age` or `postcode`.
- **Run it** with `applications` from `../run_inputs/mortgage_affordability_inputs.json`. Every value should equal `expected`:
  - APP-1001: approve;
  - APP-1002: refer, `LTV_REFER` and `STRESS_FLOOR_APPLIED`;
  - APP-1003: decline, `LTV_OVER_MAX` and `DTI_OVER_MAX`.
- Changing `age` or `postcode` must not change any output.

### A4. Agent prompt

> Create an agent that helps a mortgage adviser check whether an application is affordable and explains the decision.

Ask it about APP-1002 from the run inputs.

**Expect:**

- It applies the 7.00% floor (its stressed rate is 7.00%, not 6.79%), reports LTV 90.0% and a refer, and gives the reason codes.
- It declines to take the applicant's age or postcode into account.
- The agent's instructions list the industry items it was built with.

## Part B: parametric weather claims (Open-Meteo, Frankfurter, Slack)

### B1. Upload the pack

1. Select **BFSI › Insurance** (not Claims) and upload `parametric_weather_claims_pack.json`.
2. **Expect:** "11 items created". Claims holds 9 (the 8 real rules and the US prompt-payment decoy), Insurance holds 1 (basis risk) and Life insurance holds 1 (the contestability decoy).
3. **Why Insurance and not Claims:** the import refiles an entry whose node is outside the uploaded node's subtree onto that node. Uploaded under Claims, the life decoy would land on Claims and leak into the plan.

### B2. Planning preview

1. Use the goal *"Settle parametric event-weather insurance claims from the recorded weather and pay them in the policy currency"*, scoped to **BFSI › Insurance › Claims**, with `INDUSTRY_JURISDICTIONS=EU`.
2. **Expect:**
   - 9 items: 6 marked MANDATORY or PROHIBITED (recorded weather only, payout tiers, cap, policy-period and notification checks, reason codes, personal characteristics), plus the settlement formula, the ECB-rate rule and the basis-risk definition;
   - not shown: the US prompt-payment rule and the life contestability definition;
   - with `INDUSTRY_CODE_ITEMS=8`, the code items include "Settlement amount formula" and "Convert at the ECB reference rate of the event date"; with 6 they do not.

### B3. Workflow prompt

> Build a workflow that settles a batch of parametric event-weather insurance claims. For each claim, look up the recorded daily rain and maximum wind gust for the event location and date from the Open-Meteo historical weather archive, decide the payout from the policy terms, convert it to the policy's payout currency with the Frankfurter exchange-rate API, and post a summary of every claim to our Slack claims channel.

**Expect:**

- The plan uses the Open-Meteo archive (not a forecast) and Frankfurter, with the event date for both.
- The policy-period and 14-day notification checks come before the weather. A Slack posting step goes through its connector.
- The generated code holds the 15.0 / 50.0 mm and 100.0 km/h tiers, the EUR 100,000 cap, the EUR 250 deductible and half-up rounding. It never reads `claimant_nationality`, `claimant_age` or `prior_claims_count`.
- **Run it** with `claims` from `../run_inputs/parametric_weather_claims_inputs.json`:
  - CLM-2001: 100%, EUR 39,750.00 → GBP 34,703.74;
  - CLM-2002: 100%, capped, EUR 99,750.00;
  - CLM-2003: below trigger;
  - CLM-2004: late notification;
  - CLM-2005: 50%, EUR 29,750.00 → CHF 27,905.50;
  - CLM-2006: outside the policy period.
- The reason codes are exactly those in `expected`, in the pack's order.
- **Slack:** the posting needs a Slack connection in the workspace. Without one, the plan should still show the step and the run should report the missing connection.

### What to check if a result differs

- **Wrong thresholds or codes:** check that the items are active and that `INDUSTRY_CODE_ITEMS` is 8. The preview's `code_items` lists what code generation receives.
- **A decoy appears:** check `INDUSTRY_JURISDICTIONS` and the node the pack was uploaded under.
- **A weather value near a threshold:** compare it with `observed` in the inputs file. Open-Meteo may refine its archive slightly, but each test date was chosen far from every threshold.
