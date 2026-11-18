---
inclusion: always
---

# Product: ZombieScope

## One line
ZombieScope finds the "undead" resources in an AWS account (things nobody uses that still cost money every month) and lays them to rest in a haunted graveyard UI, with a plain-English cause of death and a safe cleanup plan for each one.

## Who it is for
1. Solo founders and small teams who run AWS without a FinOps person.
2. Freelancers and agencies who inherit a client's AWS account and need a quick health check.
3. Students and hobbyists who left something running after a tutorial and got a surprise bill.

## The problem
Forgotten resources keep billing quietly: unattached EBS volumes, idle Elastic IPs, stopped instances that still hold disks, old snapshots, load balancers with no targets, NAT gateways with almost no traffic. The AWS console spreads them across many pages and regions, so small accounts rarely look.

## What the product does
1. Scan: a read-only scanner walks every enabled region and collects candidate resources with the evidence for why each looks dead (attachment state, last activity, metrics).
2. Price: each zombie gets an estimated monthly cost from a local price table, so the user sees "this is costing you about $X per month".
3. Graveyard: the web app shows each zombie as a tombstone. Bigger cost means a bigger stone. Age shows as "died N days ago". Users can filter by region, type and cost.
4. Coroner: an AI explanation per zombie (cause of death, risk of deleting it, what to check first). The AI is optional and the app works without it.
5. Exorcism plan: for each zombie the app generates a reviewable cleanup script (AWS CLI), with a snapshot or backup step first where data could be lost. The app never runs the script itself.
6. Resurrect: the user can mark a resource as "intentionally alive", which tags it and removes it from future graveyards.

## Hard product rules
1. Read-only by design. The scanner uses only Describe/List/Get calls. Nothing in this repository deletes, stops or modifies cloud resources.
2. Credentials never leave the user's machine. The scanner runs locally and writes a JSON report. The web app reads that report in the browser.
3. A built-in demo graveyard (synthetic data) lets anyone, including judges, try the full experience without an AWS account.
4. Costs are estimates. The UI says so next to every number and links to the price table used.
5. The spooky theme must help the task, not hide it: cost, age and evidence stay readable at a glance, and every themed control has a plain label.

## Out of scope for the hackathon build
1. Automatic deletion of anything.
2. Multi-account organizations, Azure, GCP.
3. Paid features, user accounts, billing.
