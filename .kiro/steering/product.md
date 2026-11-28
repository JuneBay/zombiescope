---
inclusion: always
---

# Product: ZombieScope

## One line
ZombieScope finds the "undead" resources in an AWS account (things nobody uses that still cost money every month) and lays them to rest in a haunted graveyard UI, with a plain-English cause of death and a reviewable cleanup script for each one.

## Who it is for
1. Solo founders and small teams who run AWS without a FinOps person.
2. Freelancers and agencies who inherit a client's AWS account and need a quick health check.
3. Students and hobbyists who left something running after a tutorial and got a surprise bill.

## The problem
Forgotten resources keep billing quietly: unattached EBS volumes, idle Elastic IPs, stopped instances that still hold disks, old snapshots, load balancers with no targets, NAT gateways with almost no traffic. The AWS console spreads them across many pages and regions, so small accounts rarely look.

## What the product does (as built)
1. Scan: a read-only scanner walks the chosen regions (or every enabled region) and collects candidate resources with the evidence for why each looks dead (attachment state, age, CloudWatch traffic, target health). Resources tagged `zombiescope:ignore=true` are skipped.
2. Price: each zombie gets an estimated monthly cost from a local price table, so the user sees "this is costing you about $X per month". Every cost is labelled as an estimate.
3. Graveyard: the web app shows each zombie as a tombstone. Bigger cost means a bigger stone (five tiers: Pebble, Small, Medium, Large, Colossal, with a size legend). Age shows as moss on the stone, and the coroner panel lists the age in days (or "not reported"). Users can filter by region, resource type and cost, and sort by cost or age.
4. Coroner: a rule-based explanation per zombie (cause of death, risk of deleting it, what to check first), attached by the scanner with `--coroner`. It needs no AI.
5. Exorcism plan: each finding carries a reviewable cleanup script (AWS CLI), with a snapshot step first in the unattached-volume and stopped-instance plans (stopped instances with at least one volume, not Spot). The coroner panel shows it with a "Copy to clipboard" button. The app never runs the script.
6. Resurrect: the user can mark a finding "intentionally alive". The app moves it to a "Spared" section and remembers the choice in the browser's localStorage. The coroner panel also shows an `aws ec2 create-tags` command (for EC2 resources) that adds `zombiescope:ignore=true` (replace a redacted display ID with the real ID); the user runs it themselves, and the scanner skips tagged resources on later scans. The app does not tag anything.

## Hard product rules
1. Read-only by design. The scanner uses only Describe/List/Get calls. No code in this repository deletes, stops or modifies resources in a real AWS account (tests and the demo server create resources only in moto); cleanup scripts are text for the user to review and run.
2. Credentials never leave the user's machine. The scanner runs locally and writes a JSON report. The web app reads that report in the browser.
3. A built-in demo graveyard (synthetic data) lets anyone, including judges, try the full experience without an AWS account.
4. Costs are estimates. The UI says so next to every number. A link from the UI to the price table is not built in this version; the tables live in `scanner/zombiescope/prices/*.json` and the README describes them.
5. The spooky theme must help the task, not hide it: cost, age and evidence stay readable at a glance, and every themed control has a plain label.

## Not built in this version
1. AI coroner (an explanation written by a language model). Only the rule-based coroner exists.
2. "Died N days ago" text on the stones. Age shows as moss on the stone and as "N days" in the coroner panel.
3. A link from the UI to the price table.
4. Tagging a resource from the app. The app only shows the tag command and remembers the choice locally.

## Out of scope for the hackathon build
1. Automatic deletion of anything.
2. Multi-account organizations, Azure, GCP.
3. Paid features, user accounts, billing.
