# Multi-Tenant EC2 Onboarding API

A FastAPI-based service for automated multi-tenant EC2 instance provisioning with GitHub Actions integration.

## 🚀 Features

### 1. 🖥️ Automated EC2 Provisioning
Instantly spin up dedicated Ubuntu 22.04 LTS EC2 instances for each tenant with a single API call.

- **Instance Type**: `t2.medium` (2 vCPU, 4GB RAM)
- **Pre-configured**: Python 3, pip, git, curl, unzip installed via user-data script
- **Auto-tagging**: Instances tagged with `Name: anomaly-{tenant}` and `Tenant: {tenant}`
- **Public IP**: Automatically assigned for external access
- **Default VPC**: Uses your AWS region's default VPC and subnet

### 2. 🔑 SSH Key Management (S3 Storage)
Secure RSA keypair generation with cloud-native storage—perfect for Lambda deployments.

- **2048-bit RSA**: Industry-standard key strength
- **In-memory generation**: Keys never touch local disk (Lambda-compatible)
- **S3 storage**: Private keys stored at `s3://{bucket}/ssh-keys/{tenant}/{tenant}_id_rsa.pem`
- **AES256 encryption**: Server-side encryption enabled by default
- **Public access blocked**: S3 bucket configured with all public access denied
- **Auto-injection**: Public key automatically added to instance's `authorized_keys`

### 3. 🐙 GitHub Integration
Seamlessly connects with GitHub to manage environments and encrypted secrets for CI/CD pipelines.

- **Environment creation**: Auto-creates `tenant-feature/{tenant-name}` environment
- **Encrypted secrets**: Uses libsodium (NaCl) sealed box encryption for GitHub API
- **Secrets pushed**:
  | Secret | Description |
  |--------|-------------|
  | `AWS_ACCESS_KEY_ID` | Tenant's AWS access key |
  | `AWS_SECRET_ACCESS_KEY` | Tenant's AWS secret key |
  | `INSTANCE_IP` | EC2 public IP address |
  | `EC2_HOST` | Same as INSTANCE_IP (for SSH) |
  | `EC2_USER` | SSH username (`ubuntu`) |
  | `EC2_SSH_KEY` | Private SSH key content |
  | `OPENAI_API_KEY` | Tenant's OpenAI API key |
  | `GOOGLE_API_KEY` | Optional Google API key |
  | `S3_PEM_KEY_PATH` | S3 URI of the PEM file |
  | `GH_PAT` | GitHub PAT for workflows |

- **Branch creation**: Creates `feature/{tenant}` branch from `master`
- **Config file**: Commits `tenants/{tenant}.env` with tenant configuration

### 4. 🛡️ Security Groups
Tenant-isolated network security with minimal attack surface.

- **Unique per tenant**: Security group named `{tenant}-sg`
- **Allowed ports**:
  | Port | Protocol | Purpose |
  |------|----------|---------|
  | 22 | TCP | SSH access |
  | 8000 | TCP | Application API |
- **Source**: `0.0.0.0/0` (configurable for production)
- **Automatic cleanup**: Security group reused if tenant re-onboards

### 5. 🌿 Branch-based Deployment
Git-flow friendly architecture for multi-tenant CI/CD.

- **Branch pattern**: `feature/{tenant-name}`
- **Environment mapping**: Each branch maps to a GitHub environment
- **Isolated configs**: Tenant-specific `.env` files in `tenants/` directory
- **Workflow ready**: Compatible with GitHub Actions branch triggers

### 6. ☁️ AWS Lambda Ready
Serverless deployment support out of the box.

- **Mangum adapter**: ASGI handler for Lambda integration
- **No local storage**: All state stored in S3/GitHub (stateless)
- **API Gateway compatible**: Works with HTTP API Gateway
- **Cold start optimized**: Minimal dependencies

### 7. ✅ Input Validation
Robust request validation with clear error messages.

- **Pydantic v2**: Modern validation with `field_validator`
- **Tenant name**: Alphanumeric + hyphens, 3-50 characters
- **GitHub repo**: Must match `owner/repo-name` format
- **AWS keys**: Validates `AKIA` prefix and exact lengths
- **API keys**: Validates prefixes and minimum lengths

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           ONBOARDING FLOW                                   │
└─────────────────────────────────────────────────────────────────────────────┘

  ┌──────────┐         ┌──────────────────┐         ┌─────────────────┐
  │  Client  │────────▶│  FastAPI / Lambda │────────▶│    AWS EC2      │
  │  (POST)  │         │    Onboard API    │         │  (t2.medium)    │
  └──────────┘         └────────┬─────────┘         └─────────────────┘
                                │
            ┌───────────────────┼───────────────────┐
            │                   │                   │
            ▼                   ▼                   ▼
    ┌───────────────┐   ┌───────────────┐   ┌───────────────┐
    │   AWS S3      │   │    GitHub     │   │  AWS VPC      │
    │  (PEM Keys)   │   │  (Secrets +   │   │  (Security    │
    │               │   │   Branches)   │   │   Groups)     │
    └───────────────┘   └───────────────┘   └───────────────┘

┌─────────────────────────────────────────────────────────────────────────────┐
│                           STEP-BY-STEP FLOW                                 │
└─────────────────────────────────────────────────────────────────────────────┘

  1. Client sends POST /onboard with tenant details
  2. API validates input (Pydantic)
  3. Generate SSH keypair (in-memory)
  4. Upload private key to S3 (encrypted)
  5. Create/reuse Security Group in default VPC
  6. Launch EC2 with public key in user-data
  7. Wait for instance to be running
  8. Create GitHub environment
  9. Push encrypted secrets to GitHub
  10. Create feature branch & commit tenant config
  11. Return success response with all details
```

## 📋 Prerequisites

- Python 3.10+
- AWS Account with EC2/S3 permissions
- GitHub Personal Access Token (PAT) with repo/environment permissions

## 🛠️ Installation

### Local Development

```bash
# Clone the repository
git clone https://github.com/your-org/your-repo.git
cd your-repo

# Create virtual environment
python -m venv venv

# Activate virtual environment
# Windows:
.\venv\Scripts\activate
# Linux/Mac:
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

### Environment Variables

Create a `.env` file or set the following environment variables:

```bash
# Required
GITHUB_PAT=ghp_xxxxxxxxxxxxxxxxxxxx      # GitHub Personal Access Token

# Optional (with defaults)
AWS_REGION=us-east-1                       # AWS Region
UBUNTU_AMI=ami-0360c520857e3138f           # Ubuntu 22.04 LTS AMI
S3_BUCKET_NAME=tenant-ssh-keys             # S3 bucket for PEM keys
```

> **Note:** The GitHub repository is now specified per-request in the API payload, allowing each user to configure their own project repository.

## 🏃 Running the API

### Local Development

```bash
# Start the development server
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

### AWS Lambda Deployment

The API is Lambda-ready with Mangum ASGI adapter:

```bash
# Package for Lambda
mkdir -p build
cp main.py requirements.txt build/
pip install -r requirements.txt -t build/
cd build && zip -r9 ../deployment.zip . && cd ..
```

## 📡 API Endpoints

### Health Check

```http
GET /
GET /health
```

### Onboard New Tenant

```http
POST /onboard
Content-Type: application/json

{
    "tenant_name": "acme-corp",
    "github_repo": "your-org/your-project",
    "openai_api_key": "sk-xxxxxxxxxxxx",
    "aws_access_key": "AKIAXXXXXXXXXXXXXXXX",
    "aws_secret_key": "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
    "google_api_key": "optional-google-api-key"
}
```

**Response:**
```json
{
    "tenant": "acme-corp",
    "github_repo": "your-org/your-project",
    "branch": "feature/acme-corp",
    "instance_id": "i-0123456789abcdef0",
    "instance_ip": "54.123.45.67",
    "ssh_key_s3_path": "s3://tenant-ssh-keys/ssh-keys/acme-corp/acme-corp_id_rsa.pem",
    "environment": "tenant-feature/acme-corp",
    "note": "✅ EC2 launched. SSH key generated and stored on S3. GitHub secrets configured."
}
```

### Get Tenant PEM Info

```http
GET /tenant/{tenant_name}/pem?aws_access_key=AKIAXXX&aws_secret_key=xxx
```

## 🗄️ S3 PEM Key Storage

SSH private keys are securely stored on S3 with:

- **Server-side encryption (AES256)**
- **Public access blocked**
- **Organized path structure**: `s3://{bucket}/ssh-keys/{tenant}/{tenant}_id_rsa.pem`

### Retrieving PEM Key from S3

```bash
# Using AWS CLI
aws s3 cp s3://tenant-ssh-keys/ssh-keys/acme-corp/acme-corp_id_rsa.pem ./acme-corp.pem
chmod 600 ./acme-corp.pem

# SSH into instance
ssh -i ./acme-corp.pem ubuntu@<instance-ip>
```

### Using boto3 (Python)

```python
import boto3

s3 = boto3.client('s3')
response = s3.get_object(
    Bucket='tenant-ssh-keys',
    Key='ssh-keys/acme-corp/acme-corp_id_rsa.pem'
)
pem_content = response['Body'].read().decode('utf-8')
```

## 🔐 Security

- **No hardcoded credentials**: All sensitive values via environment variables
- **Encrypted GitHub secrets**: Using libsodium (NaCl) for GitHub API encryption
- **S3 encryption**: AES256 server-side encryption for PEM keys
- **Security groups**: Tenant-isolated with minimal port exposure (22, 8000)

## 📁 Project Structure

```
fast-api-ec2-multi/
├── main.py              # FastAPI application
├── requirements.txt     # Python dependencies
├── README.md           # This file
├── test.py             # Alternative SSM-based implementation
└── venv/               # Virtual environment (not in repo)
```

## 🔄 GitHub Actions Integration

The API integrates with GitHub Actions by:

1. Creating environment `tenant-feature/{tenant-name}`
2. Pushing encrypted secrets:
   - `AWS_ACCESS_KEY_ID`
   - `AWS_SECRET_ACCESS_KEY`
   - `INSTANCE_IP`
   - `OPENAI_API_KEY`
   - `GOOGLE_API_KEY` (optional)
   - `EC2_HOST`
   - `EC2_USER`
   - `EC2_SSH_KEY`
   - `S3_PEM_KEY_PATH`
3. Creating tenant config file at `tenants/{tenant}.env`

### Example GitHub Actions Workflow

```yaml
name: Deploy to Tenant EC2

on:
  push:
    branches:
      - feature/*

jobs:
  deploy:
    runs-on: ubuntu-latest
    environment: tenant-${{ github.ref_name }}
    
    steps:
    - uses: actions/checkout@v3
    
    - name: Deploy to EC2
      uses: appleboy/ssh-action@v1.0.0
      with:
        host: ${{ secrets.EC2_HOST }}
        username: ${{ secrets.EC2_USER }}
        key: ${{ secrets.EC2_SSH_KEY }}
        script: |
          cd /home/ubuntu/app
          git pull origin ${{ github.ref_name }}
          pip install -r requirements.txt
          sudo systemctl restart myapp
```

## ⚙️ How It Works

### Onboarding Process (Detailed)

```
POST /onboard
     │
     ▼
┌────────────────────────────────────────┐
│  1. INPUT VALIDATION                   │
│  - Sanitize tenant name (lowercase)    │
│  - Validate GitHub repo format         │
│  - Validate AWS credentials format     │
│  - Validate API key formats            │
└────────────────────────────────────────┘
     │
     ▼
┌────────────────────────────────────────┐
│  2. SSH KEY GENERATION                 │
│  - Generate 2048-bit RSA keypair       │
│  - Store in memory (not on disk)       │
│  - Format public key for authorized_keys│
└────────────────────────────────────────┘
     │
     ▼
┌────────────────────────────────────────┐
│  3. S3 BUCKET SETUP                    │
│  - Check if bucket exists              │
│  - Create bucket if needed             │
│  - Enable AES256 encryption            │
│  - Block all public access             │
│  - Upload PEM key with metadata        │
└────────────────────────────────────────┘
     │
     ▼
┌────────────────────────────────────────┐
│  4. AWS INFRASTRUCTURE                 │
│  - Find default VPC                    │
│  - Find available subnet               │
│  - Create/reuse security group         │
│  - Configure ingress rules (22, 8000)  │
└────────────────────────────────────────┘
     │
     ▼
┌────────────────────────────────────────┐
│  5. EC2 INSTANCE LAUNCH                │
│  - Launch Ubuntu 22.04 t2.medium       │
│  - Inject public key via user-data     │
│  - Tag with tenant name                │
│  - Wait for "running" state            │
│  - Retrieve public IP address          │
└────────────────────────────────────────┘
     │
     ▼
┌────────────────────────────────────────┐
│  6. GITHUB INTEGRATION                 │
│  - Create environment via API          │
│  - Fetch environment's public key      │
│  - Encrypt secrets with NaCl           │
│  - Push all secrets to environment     │
│  - Create feature branch from master   │
│  - Commit tenant .env file             │
└────────────────────────────────────────┘
     │
     ▼
┌────────────────────────────────────────┐
│  7. RESPONSE                           │
│  - Return tenant details               │
│  - Return instance ID & IP             │
│  - Return S3 PEM path                  │
│  - Return GitHub branch & environment  │
└────────────────────────────────────────┘
```

## 📊 Validation Rules

| Field | Requirements |
|-------|-------------|
| `tenant_name` | 3-50 chars, alphanumeric + hyphens only |
| `github_repo` | Format: `owner/repo-name` (e.g., `myorg/my-project`) |
| `openai_api_key` | Must start with `sk-`, min 20 chars |
| `aws_access_key` | Must start with `AKIA`, exactly 20 chars |
| `aws_secret_key` | Exactly 40 chars |
| `google_api_key` | Optional, min 20 chars if provided |

## 🐛 Troubleshooting

### Common Issues

1. **No default VPC found**
   - Ensure your AWS region has a default VPC
   - Or create one: `aws ec2 create-default-vpc`

2. **GitHub API errors**
   - Verify `GITHUB_PAT` has `repo` and `admin:org` scopes
   - Check rate limits

3. **S3 bucket creation fails**
   - Bucket names must be globally unique
   - Update `S3_BUCKET_NAME` to a unique value

## 📝 License

MIT License - See [LICENSE](LICENSE) for details.

## 🤝 Contributing

1. Fork the repository
2. Create feature branch (`git checkout -b feature/amazing`)
3. Commit changes (`git commit -m 'Add amazing feature'`)
4. Push to branch (`git push origin feature/amazing`)
5. Open a Pull Request

