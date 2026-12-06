locals {
  source_dir     = "${path.module}/../output/source"
  package_dir    = "${path.module}/../output/package"
  partition_file = "${path.module}/../output/partition.json"

  # The partition written by the optimizer: the name, memory and functions of every composite.
  # Without the file there are no composites, so 'tofu destroy' also works after the output is gone
  partition = fileexists(local.partition_file) ? jsondecode(file(local.partition_file)) : []

  composites = [for composite in local.partition : composite.name]

  # Each composite is deployed with the total memory of its functions, as computed by the optimizer, but at least
  # min_memory: below 1769 MB Lambda gives only a proportional share of one vCPU, which slows down CPU-bound functions
  memory_sizes = { for composite in local.partition : composite.name => max(composite.memory, var.min_memory) }
}
