terraform {
  required_version = ">= 1.5.0"

  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 2.30"
    }
  }
}

provider "kubernetes" {
  config_path    = var.kubeconfig_path
  config_context = var.kube_context
}

resource "kubernetes_namespace" "studio" {
  metadata {
    name = "edxso-studio"
    labels = {
      app         = "edxso-video-studio"
      environment = "production-demo"
    }
  }
}

# 1. ConfigMap (Normal settings)
resource "kubernetes_config_map" "app_config" {
  metadata {
    name      = "studio-config"
    namespace = kubernetes_namespace.studio.metadata[0].name
  }

  data = {
    API_BASE_URL  = var.api_base_url
    REDIS_HOST    = "redis-svc"
    REDIS_PORT    = "6379"
    POSTGRES_HOST = "postgres-svc"
    POSTGRES_PORT = "5432"
    POSTGRES_DB   = "edxso_studio"
    POSTGRES_USER = "studio_app_user"
  }
}

# 2. Secret (Passwords)
resource "kubernetes_secret" "app_secrets" {
  metadata {
    name      = "studio-secrets"
    namespace = kubernetes_namespace.studio.metadata[0].name
  }

  data = {
    POSTGRES_PASSWORD = var.db_password
    API_KEYS          = var.api_keys
  }

  type = "Opaque"
}

# 3. Redis Queue Deployment
resource "kubernetes_deployment" "redis" {
  metadata {
    name      = "redis-queue"
    namespace = kubernetes_namespace.studio.metadata[0].name
    labels    = { app = "redis" }
  }

  spec {
    replicas = 1
    selector {
      match_labels = { app = "redis" }
    }

    template {
      metadata {
        labels = { app = "redis" }
      }

      spec {
        container {
          name  = "redis"
          image = "redis:7-alpine"
          port {
            container_port = 6379
          }
          resources {
            requests = { cpu = "100m", memory = "128Mi" }
            limits   = { cpu = "250m", memory = "256Mi" }
          }
        }
      }
    }
  }
}

# 4. Redis Queue Internal Service (Matches REDIS_HOST = "redis-svc")
resource "kubernetes_service" "redis_svc" {
  metadata {
    name      = "redis-svc"
    namespace = kubernetes_namespace.studio.metadata[0].name
  }

  spec {
    selector = { app = "redis" }
    port {
      port        = 6379
      target_port = 6379
    }
    type = "ClusterIP"
  }
}


# 5. PostgreSQL Database Deployment
resource "kubernetes_deployment" "postgres" {
  metadata {
    name      = "postgres-db"
    namespace = kubernetes_namespace.studio.metadata[0].name
    labels    = { app = "postgres" }
  }

  spec {
    replicas = 1
    selector {
      match_labels = { app = "postgres" }
    }

    template {
      metadata {
        labels = { app = "postgres" }
      }

      spec {
        container {
          name  = "postgres"
          image = "postgres:16-alpine"
          port {
            container_port = 5432
          }

          env {
            name  = "POSTGRES_DB"
            value = "edxso_studio"
          }
          env {
            name  = "POSTGRES_USER"
            value = "studio_app_user"
          }
          env {
            name = "POSTGRES_PASSWORD"
            value_from {
              secret_key_ref {
                name = kubernetes_secret.app_secrets.metadata[0].name
                key  = "POSTGRES_PASSWORD"
              }
            }
          }

          resources {
            requests = { cpu = "200m", memory = "256Mi" }
            limits   = { cpu = "500m", memory = "512Mi" }
          }
        }
      }
    }
  }
}

# 6. PostgreSQL Internal Service (Matches POSTGRES_HOST = "postgres-svc")
resource "kubernetes_service" "postgres_svc" {
  metadata {
    name      = "postgres-svc"
    namespace = kubernetes_namespace.studio.metadata[0].name
  }

  spec {
    selector = { app = "postgres" }
    port {
      port        = 5432
      target_port = 5432
    }
    type = "ClusterIP"
  }
}


# 7. Video API Deployment & Service
resource "kubernetes_deployment" "video_api" {
  metadata {
    name      = "video-api"
    namespace = kubernetes_namespace.studio.metadata[0].name
    labels    = { app = "video-api" }
  }

  spec {
    replicas = 1
    selector {
      match_labels = { app = "video-api" }
    }

    template {
      metadata {
        labels = { app = "video-api" }
      }

      spec {
        container {
          name              = "video-api"
          image             = "edxso-video-studio:latest"
          image_pull_policy = "IfNotPresent"
          command           = ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
          env_from {
            secret_ref { name = kubernetes_secret.app_secrets.metadata[0].name }
          }

          port {
            container_port = 8000
          }

          env_from {
            config_map_ref {
              name = kubernetes_config_map.app_config.metadata[0].name
            }
          }

          env {
            name = "POSTGRES_PASSWORD"
            value_from {
              secret_key_ref {
                name = kubernetes_secret.app_secrets.metadata[0].name
                key  = "POSTGRES_PASSWORD"
              }
            }
          }

          liveness_probe {
            http_get {
              path = "/health"
              port = 8000
            }
            initial_delay_seconds = 10
            period_seconds        = 10
          }

          resources {
            requests = { cpu = "150m", memory = "192Mi" }
            limits   = { cpu = "500m", memory = "384Mi" }
          }
        }
      }
    }
  }
}

resource "kubernetes_service" "video_api_svc" {
  metadata {
    name      = "video-api-svc"
    namespace = kubernetes_namespace.studio.metadata[0].name
  }

  spec {
    selector = { app = "video-api" }
    port {
      port        = 8000
      target_port = 8000
    }
    type = "ClusterIP"
  }
}

# 8. Background Video Worker Deployment (Graceful shutdown keeps credits safe)
resource "kubernetes_deployment" "video_worker" {
  metadata {
    name      = "video-worker"
    namespace = kubernetes_namespace.studio.metadata[0].name
    labels    = { app = "video-worker" }
  }

  spec {
    replicas = 1
    selector {
      match_labels = { app = "video-worker" }
    }

    template {
      metadata {
        labels = { app = "video-worker" }
      }

      spec {
        termination_grace_period_seconds = 120

        container {
          name              = "video-worker"
          image             = "edxso-video-studio:latest"
          image_pull_policy = "IfNotPresent"
          command           = ["python", "worker.py"]

          env_from {
            config_map_ref {
              name = kubernetes_config_map.app_config.metadata[0].name
            }
          }

          env {
            name = "POSTGRES_PASSWORD"
            value_from {
              secret_key_ref {
                name = kubernetes_secret.app_secrets.metadata[0].name
                key  = "POSTGRES_PASSWORD"
              }
            }
          }

          resources {
            requests = { cpu = "50m", memory = "256Mi" }
            limits   = { cpu = "500m", memory = "512Mi" }
          }
        }
      }
    }
  }
}

# 9. Zero-Trust NetworkPolicy (Isolate Redis & Postgres from external access)
resource "kubernetes_network_policy" "data_isolation" {
  metadata {
    name      = "isolate-data-layer"
    namespace = kubernetes_namespace.studio.metadata[0].name
  }

  spec {
    pod_selector {
      match_expressions {
        key      = "app"
        operator = "In"
        values   = ["redis", "postgres"]
      }
    }

    ingress {
      from {
        pod_selector {
          match_expressions {
            key      = "app"
            operator = "In"
            values   = ["video-api", "video-worker"]
          }
        }
      }
    }

    policy_types = ["Ingress"]
  }
}


# 10. Prometheus Configuration & Alert Rules ConfigMap
resource "kubernetes_config_map" "prometheus_config" {
  metadata {
    name      = "prometheus-config"
    namespace = kubernetes_namespace.studio.metadata[0].name
  }

  data = {
    "prometheus.yml" = file("${path.module}/monitoring/prometheus.yml")
    "alerts.yml"     = file("${path.module}/monitoring/alerts.yml")
  }
}

# 11. Prometheus Deployment & Service
resource "kubernetes_deployment" "prometheus" {
  metadata {
    name      = "prometheus"
    namespace = kubernetes_namespace.studio.metadata[0].name
    labels    = { app = "prometheus" }
  }

  spec {
    replicas = 1
    selector {
      match_labels = { app = "prometheus" }
    }

    template {
      metadata {
        labels = { app = "prometheus" }
      }

      spec {
        container {
          name  = "prometheus"
          image = "prom/prometheus:v2.53.0"
          args  = ["--config.file=/etc/prometheus/prometheus.yml"]

          port {
            container_port = 9090
          }

          volume_mount {
            name       = "prom-config-vol"
            mount_path = "/etc/prometheus"
          }
        }

        volume {
          name = "prom-config-vol"
          config_map {
            name = kubernetes_config_map.prometheus_config.metadata[0].name
          }
        }
      }
    }
  }
}

resource "kubernetes_service" "prometheus_svc" {
  metadata {
    name      = "prometheus-svc"
    namespace = kubernetes_namespace.studio.metadata[0].name
  }

  spec {
    selector = { app = "prometheus" }
    port {
      port        = 9090
      target_port = 9090
    }
    type = "ClusterIP"
  }
}

# 12. Grafana Deployment & Service (For Live 6-Graph Dashboard Screenshot)
resource "kubernetes_deployment" "grafana" {
  metadata {
    name      = "grafana"
    namespace = kubernetes_namespace.studio.metadata[0].name
    labels    = { app = "grafana" }
  }

  spec {
    replicas = 1
    selector {
      match_labels = { app = "grafana" }
    }

    template {
      metadata {
        labels = { app = "grafana" }
      }

      spec {
        container {
          name  = "grafana"
          image = "grafana/grafana:11.1.0"

          port {
            container_port = 3000
          }

          env {
            name  = "GF_SECURITY_ADMIN_USER"
            value = "admin"
          }
          env {
            name  = "GF_SECURITY_ADMIN_PASSWORD"
            value = "admin123"
          }
        }
      }
    }
  }
}

resource "kubernetes_service" "grafana_svc" {
  metadata {
    name      = "grafana-svc"
    namespace = kubernetes_namespace.studio.metadata[0].name
  }

  spec {
    selector = { app = "grafana" }
    port {
      port        = 3000
      target_port = 3000
    }
    type = "ClusterIP"
  }
}

