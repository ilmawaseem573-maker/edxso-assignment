variable "kubeconfig_path" {
  type        = string
  description = "Path to kubeconfig file inside GitHub Codespaces"
  default     = "~/.kube/config"
}

variable "kube_context" {
  type        = string
  description = "Kubernetes context name for local kind cluster"
  default     = "kind-edxso-cluster"
}

variable "api_base_url" {
  type        = string
  description = "API Base URL"
  default     = "http://cluster.local"
}

variable "db_password" {
  type        = string
  description = "PostgreSQL password via TF_VAR_db_password"
  sensitive   = true
}

variable "api_keys" {
  type      = string
  sensitive = true
}
