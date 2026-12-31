# Phase 6, steps 6.4 and 6.5: a few key metrics, a dashboard, and alarms by email.
#
# Kept inside CloudWatch's free allowance on purpose:
#   custom metrics  10 of 10 free  (log metric filters, no dimensions: each dimension value is a new metric)
#   alarms          6 of 10 free
#   dashboards      1 of 3 free
# The metrics come from the JSON lines the functions already print, through log
# metric filters: no code calls CloudWatch, nothing extra runs per request.
#
#   metric (AnalystAgents/<env>)  from
#   RunsDone, RunsCantAnswer      orchestrator {"event": "finished", "status": ...}
#   RunsFailed                    orchestrator "finished" with status failed, "permanent_error",
#                                 "temporary_error" with retry false (last attempt),
#                                 and the sweeper's {"event": "sweep", "failed": n}
#   Requeues                      sweeper {"event": "requeued"}
#   PoisonMessages                orchestrator {"event": "poison_message"}
#   EvalAccuracy                  evaluator {"event": "eval_finished", "accuracy": ...} (6.6), nightly
#   (lost leases are rare: they stay in the logs, to keep within the 10 free metrics)
#   SandboxColdStarts             sandbox {"event": "sandbox_run", "cold": true}
#   ModelRetries                  orchestrator "finished" line's model_retries
#   Tokens                        orchestrator "finished" line's used.tokens: the cost signal
#                                 (Groq's free tier costs $0, so tokens are what would cost money)
#   EarlyExits                    api {"event": "early_exit"}: unanswerable, never queued
# Rule-check failures *by check* would need a dimension per check (a metric each):
# they are counted on the run's trace instead (span events, 2.9).
#
# The log groups are created by the pipeline and sandbox modules: call this module
# after them (depends_on), or the filters fail with "log group does not exist".

variable "env" {
  type = string
}

variable "region" {
  type = string
}

variable "alert_email" {
  type        = string
  sensitive   = true
  description = "Where alarms go. Set in the git-ignored local.auto.tfvars, never in a .tf file"
}

variable "queue_name" {
  type = string
}

variable "dlq_name" {
  type = string
}

locals {
  prefix    = "analyst-agents-${var.env}"
  namespace = "AnalystAgents/${var.env}"
  functions = ["api", "orchestrator", "sweeper", "sandbox", "catalog", "storage", "evaluator"]
  log       = { for f in local.functions : f => "/aws/lambda/${local.prefix}-${f}" }

  # name => [log group, filter pattern, value]
  filters = {
    done            = ["orchestrator", "{ $.event = \"finished\" && $.status = \"done\" }", "1"]
    cant_answer     = ["orchestrator", "{ $.event = \"finished\" && $.status = \"cant_answer\" }", "1"]
    failed_finished = ["orchestrator", "{ $.event = \"finished\" && $.status = \"failed\" }", "1"]
    failed_error    = ["orchestrator", "{ $.event = \"permanent_error\" }", "1"]
    failed_last_try = ["orchestrator", "{ $.event = \"temporary_error\" && $.retry IS FALSE }", "1"]
    failed_sweeper  = ["sweeper", "{ $.event = \"sweep\" && $.failed > 0 }", "$.failed"]
    requeues        = ["sweeper", "{ $.event = \"requeued\" }", "1"]
    poison          = ["orchestrator", "{ $.event = \"poison_message\" }", "1"]
    eval_accuracy   = ["evaluator", "{ $.event = \"eval_finished\" }", "$.accuracy"]
    cold_starts     = ["sandbox", "{ $.event = \"sandbox_run\" && $.cold IS TRUE }", "1"]
    model_retries   = ["orchestrator", "{ $.event = \"finished\" && $.model_retries > 0 }", "$.model_retries"]
    tokens          = ["orchestrator", "{ $.event = \"finished\" && $.used.tokens > 0 }", "$.used.tokens"]
    early_exits     = ["api", "{ $.event = \"early_exit\" }", "1"]
  }
  # several filters feed one metric (every way a run can end up failed)
  metric_of = {
    done         = "RunsDone", cant_answer = "RunsCantAnswer", failed_finished = "RunsFailed",
    failed_error = "RunsFailed", failed_last_try = "RunsFailed", failed_sweeper = "RunsFailed",
    requeues     = "Requeues", poison = "PoisonMessages", eval_accuracy = "EvalAccuracy",
    cold_starts  = "SandboxColdStarts", model_retries = "ModelRetries", tokens = "Tokens",
    early_exits  = "EarlyExits"
  }
}

# --- 6.4: metrics from the logs ----------------------------------------------------

resource "aws_cloudwatch_log_metric_filter" "this" {
  for_each       = local.filters
  name           = "${local.prefix}-${each.key}"
  log_group_name = local.log[each.value[0]]
  pattern        = each.value[1]
  metric_transformation {
    name      = local.metric_of[each.key]
    namespace = local.namespace
    value     = each.value[2]
    unit      = each.key == "eval_accuracy" ? "None" : "Count" # accuracy is a fraction, not a count
  }
}

# --- 6.1: where spans are stored -------------------------------------------------------
# X-Ray's OTLP endpoint writes each span as a line here (the x-aws-log-group header),
# so traces are searchable with Logs Insights without account-wide Transaction Search.
resource "aws_cloudwatch_log_group" "spans" {
  name              = "/analyst-agents/${var.env}/spans"
  retention_in_days = 14
}

output "spans_log_group" {
  value = aws_cloudwatch_log_group.spans.name
}

# --- 6.5: alarms, by email ------------------------------------------------------------

resource "aws_sns_topic" "alarms" {
  name = "${local.prefix}-alarms"
}

# AWS sends a confirmation email first: alarms reach the inbox only after the link in it is clicked
resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

locals {
  # name => [namespace, metric, dimensions, statistic, threshold, description]
  alarms = {
    dlq-not-empty = ["AWS/SQS", "ApproximateNumberOfMessagesVisible", { QueueName = var.dlq_name }, "Maximum", 0,
    "A message reached the dead-letter queue: it failed 3 times (4.11e). Read it, fix, redrive."]
    runs-failed = [local.namespace, "RunsFailed", {}, "Sum", 0,
    "At least one run failed in the last 5 minutes. Its record has the reason."]
    orchestrator-errors = ["AWS/Lambda", "Errors", { FunctionName = "${local.prefix}-orchestrator" }, "Sum", 0,
    "The orchestrator raised (temporary errors and poison messages do this on purpose; many in a row do not)."]
    sandbox-throttled = ["AWS/Lambda", "Throttles", { FunctionName = "${local.prefix}-sandbox" }, "Sum", 0,
    "The sandbox hit its concurrency limit: runs are waiting for it."]
  }
}

resource "aws_cloudwatch_metric_alarm" "this" {
  for_each            = local.alarms
  alarm_name          = "${local.prefix}-${each.key}"
  alarm_description   = each.value[5]
  namespace           = each.value[0]
  metric_name         = each.value[1]
  dimensions          = each.value[2]
  statistic           = each.value[3]
  threshold           = each.value[4]
  comparison_operator = "GreaterThanThreshold"
  period              = 300
  evaluation_periods  = 1
  treat_missing_data  = "notBreaching" # no data = nothing happened, not an alarm
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

# The nightly evaluation got worse (6.6): fewer than 4 of the 5 smoke questions right
resource "aws_cloudwatch_metric_alarm" "eval_accuracy" {
  alarm_name          = "${local.prefix}-eval-accuracy"
  alarm_description   = "The nightly smoke evaluation scored below 0.8: check the evaluator's log line for which question failed."
  namespace           = local.namespace
  metric_name         = "EvalAccuracy"
  statistic           = "Minimum"
  threshold           = 0.8
  comparison_operator = "LessThanThreshold"
  period              = 86400
  evaluation_periods  = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}

# Rising cost: Groq's free tier costs $0, so tokens are the signal. ~5,000 tokens a run:
# 250,000 in an hour is ~50 runs, far above normal use for this project.
resource "aws_cloudwatch_metric_alarm" "tokens" {
  alarm_name          = "${local.prefix}-tokens-per-hour"
  alarm_description   = "Unusually many tokens in an hour (a loop, a flood of requests, or a prompt grown too big)."
  namespace           = local.namespace
  metric_name         = "Tokens"
  statistic           = "Sum"
  threshold           = 250000
  comparison_operator = "GreaterThanThreshold"
  period              = 3600
  evaluation_periods  = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}

# --- 6.5: one dashboard ---------------------------------------------------------------

locals {
  custom = [for m in ["RunsDone", "RunsCantAnswer", "RunsFailed", "EarlyExits"] : [local.namespace, m]]
  lambda_by_fn = { for stat in ["Errors", "Throttles"] : stat => [
    for f in local.functions : ["AWS/Lambda", stat, "FunctionName", "${local.prefix}-${f}"]
  ] }
  widgets = [
    { title = "Runs by outcome (per 5 min)", metrics = local.custom, stat = "Sum" },
    { title = "Orchestrator duration p95 (ms)", stat = "p95",
    metrics = [["AWS/Lambda", "Duration", "FunctionName", "${local.prefix}-orchestrator"]] },
    { title = "Sandbox duration p50 / p95 (ms) and cold starts", stat = "p95",
      metrics = [
        ["AWS/Lambda", "Duration", "FunctionName", "${local.prefix}-sandbox", { stat = "p50", label = "p50" }],
        ["AWS/Lambda", "Duration", "FunctionName", "${local.prefix}-sandbox", { label = "p95" }],
        [local.namespace, "SandboxColdStarts", { stat = "Sum", yAxis = "right" }],
    ] },
    { title = "Queue and dead-letter queue (messages visible)", stat = "Maximum",
      metrics = [["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", var.queue_name],
    ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", var.dlq_name]] },
    { title = "Lambda errors by function", metrics = local.lambda_by_fn["Errors"], stat = "Sum" },
    { title = "Lambda throttles by function", metrics = local.lambda_by_fn["Throttles"], stat = "Sum" },
    { title = "Recovery: requeues, poison messages", stat = "Sum",
    metrics = [[local.namespace, "Requeues"], [local.namespace, "PoisonMessages"]] },
    { title = "Nightly evaluation accuracy (smoke set)", stat = "Average", period = 86400,
    metrics = [[local.namespace, "EvalAccuracy"]] },
    { title = "Model retries (429s, timeouts)", stat = "Sum", metrics = [[local.namespace, "ModelRetries"]] },
    { title = "Tokens used (the cost signal)", stat = "Sum", metrics = [[local.namespace, "Tokens"]] },
  ]
}

resource "aws_cloudwatch_dashboard" "this" {
  dashboard_name = local.prefix
  dashboard_body = jsonencode({
    widgets = [for i, w in local.widgets : {
      type   = "metric"
      x      = (i % 2) * 12
      y      = floor(i / 2) * 6
      width  = 12
      height = 6
      properties = {
        title   = w.title
        region  = var.region
        stat    = w.stat
        period  = lookup(w, "period", 300)
        view    = "timeSeries"
        metrics = w.metrics
      }
    }]
  })
}

output "topic_arn" {
  value = aws_sns_topic.alarms.arn
}

output "dashboard_name" {
  value = aws_cloudwatch_dashboard.this.dashboard_name
}
