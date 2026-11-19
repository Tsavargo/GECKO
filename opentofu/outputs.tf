output "queue_urls" {
  description = "URL of the SQS queue of each composite"
  value       = { for name, queue in aws_sqs_queue.composite : name => queue.url }
}

output "seed_command" {
  description = "Sends the first message of the pipeline to the queue of the first composite"
  value       = try("aws sqs send-message --queue-url ${aws_sqs_queue.composite[local.partition[0].name].url} --message-body '\"start\"' --message-attributes '{\"key\": {\"DataType\": \"String\", \"StringValue\": \"${local.partition[0].functions[0].input}\"}}'", null)
}
