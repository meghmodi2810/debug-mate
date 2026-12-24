#!/bin/bash
# Amazon Linux 2023 EC2 Auto Scaling User Data for Debug Mate
set -euxo pipefail
exec > >(tee /var/log/user-data.log | logger -t user-data -s 2>/dev/console) 2>&1

AWS_REGION="ap-south-1"
ECR_REPO="debug-mate-api"
SSM_PREFIX="/debug-mate/prod"
LOG_GROUP="/aws/ec2/debug-mate"

# 1. Add 2 GB swap file so 1 GB RAM t3.micro instances handle embeddings/scanners safely
if [ ! -f /swapfile ]; then
  dd if=/dev/zero of=/swapfile bs=128M count=16
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo "/swapfile swap swap defaults 0 0" >> /etc/fstab
fi

# 2. Install & start Docker quickly (skip full OS upgrade to save t3.micro boot time/CPU)
dnf install -y docker
systemctl enable docker
systemctl start docker

# 3. Fetch runtime configuration from AWS SSM Parameter Store securely into root-only env file
aws ssm get-parameters-by-path \
  --region "${AWS_REGION}" \
  --path "${SSM_PREFIX}" \
  --with-decryption \
  --output json > /tmp/ssm_params.json

python3 - <<'PYEOF'
import json

with open("/tmp/ssm_params.json", encoding="utf-8") as src:
    data = json.load(src).get("Parameters", [])

with open("/etc/debug-mate.env", "w", encoding="utf-8") as fh:
    for p in data:
        key = p["Name"].rsplit("/", 1)[-1]
        val = p["Value"].replace("\n", "").strip().strip('"').strip("'")
        fh.write(f"{key}={val}\n")
PYEOF
rm -f /tmp/ssm_params.json
chmod 600 /etc/debug-mate.env

# 4. Log in to Amazon ECR and pull the latest Debug Mate container
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
ECR_REGISTRY="${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
aws ecr get-login-password --region "${AWS_REGION}" | docker login --username AWS --password-stdin "${ECR_REGISTRY}"
docker pull "${ECR_REGISTRY}/${ECR_REPO}:latest"

# 5. Run Alembic migrations idempotently, then start Debug Mate on port 8000 with CloudWatch logs
docker run --rm --env-file /etc/debug-mate.env \
  "${ECR_REGISTRY}/${ECR_REPO}:latest" \
  python -m alembic -c backend/alembic.ini upgrade head

docker rm -f debug-mate-api || true
docker run -d \
  --name debug-mate-api \
  --restart unless-stopped \
  --env-file /etc/debug-mate.env \
  -p 8000:8000 \
  --log-driver=awslogs \
  --log-opt awslogs-region="${AWS_REGION}" \
  --log-opt awslogs-group="${LOG_GROUP}" \
  --log-opt awslogs-create-group=true \
  "${ECR_REGISTRY}/${ECR_REPO}:latest"
