variable "region" {
  description = "AWS region"
  type        = string
  default     = "eu-north-1"
}

variable "scheduler" {
  description = "Scheduler used by the composite functions"
  type        = string
  default     = "persistent"

  validation {
    condition     = contains(["persistent", "oneshot", "forkjoin"], var.scheduler)
    error_message = "scheduler must be one of: persistent, oneshot, forkjoin."
  }
}

variable "min_memory" {
  description = "Smallest memory size (MB) of a composite: 1769 MB gives one full vCPU, below it Lambda gives a proportional share of one"
  type        = number
  default     = 1769

  validation {
    condition     = var.min_memory >= 128 && var.min_memory <= 10240
    error_message = "min_memory must be between 128 and 10240."
  }
}
