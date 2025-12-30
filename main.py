from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator
from github import Github, GithubException
import os
import boto3
import base64
import requests
import io
from botocore.exceptions import ClientError, BotoCoreError
from nacl import encoding, public
from urllib.parse import quote
import paramiko
import re

app = FastAPI(
    title="Multi-Tenant EC2 Onboarding API",
    description="API to onboard new tenants with EC2 instances and GitHub environments",
    version="1.0.0"
)

# ---------- CONFIG ----------
GITHUB_PAT = os.getenv("GITHUB_PAT")
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
UBUNTU_AMI = os.getenv("UBUNTU_AMI", "ami-0360c520857e3138f")  # Ubuntu 22.04 LTS us-east-1
S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME", "tenant-ssh-keys")  # S3 bucket for PEM keys
# ----------------------------


class TenantRequest(BaseModel):
    tenant_name: str = Field(..., min_length=3, max_length=50, description="Tenant name, 3–50 chars")
    github_repo: str = Field(..., description="GitHub repository in format 'owner/repo-name' (e.g., 'myorg/my-project')")
    openai_api_key: str = Field(..., description="OpenAI API key starting with sk-")
    aws_access_key: str = Field(..., min_length=16, max_length=32, description="AWS access key")
    aws_secret_key: str = Field(..., min_length=30, max_length=50, description="AWS secret key")
    google_api_key: str = Field("", description="Optional Google API key")

    @field_validator("github_repo")
    @classmethod
    def validate_github_repo(cls, v: str) -> str:
        if not re.match(r"^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$", v):
            raise ValueError("GitHub repo must be in format 'owner/repo-name'")
        return v

    @field_validator("tenant_name")
    @classmethod
    def validate_tenant_name(cls, v: str) -> str:
        if not re.match(r"^[a-zA-Z0-9-]+$", v):
            raise ValueError("Tenant name can only contain letters, numbers, and '-'")
        return v

    @field_validator("openai_api_key")
    @classmethod
    def validate_openai_key(cls, v: str) -> str:
        if not v.startswith("sk-"):
            raise ValueError("OpenAI API key must start with 'sk-'")
        if len(v) < 20:
            raise ValueError("OpenAI API key seems too short")
        return v

    @field_validator("aws_access_key")
    @classmethod
    def validate_aws_access(cls, v: str) -> str:
        if not v.startswith("AKIA") or len(v) != 20:
            raise ValueError("AWS access key must start with 'AKIA' and be 20 chars")
        return v

    @field_validator("aws_secret_key")
    @classmethod
    def validate_aws_secret(cls, v: str) -> str:
        if len(v) != 40:
            raise ValueError("AWS secret key must be 40 chars long")
        return v

    @field_validator("google_api_key")
    @classmethod
    def validate_google_key(cls, v: str) -> str:
        if v and len(v) < 20:
            raise ValueError("Google API key seems too short")
        return v


# ---------- HELPERS ----------
def sanitize(name: str) -> str:
    """Normalize tenant name (lowercase, safe chars only)"""
    return "".join(c.lower() if c.isalnum() or c == "-" else "-" for c in name).strip("-")


def get_ec2_client(access_key: str, secret_key: str):
    return boto3.client(
        "ec2",
        region_name=AWS_REGION,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key
    )


def get_s3_client(access_key: str, secret_key: str):
    """Get S3 client for storing PEM keys"""
    return boto3.client(
        "s3",
        region_name=AWS_REGION,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key
    )


def push_secret_to_github_env(github_repo: str, env: str, secret_name: str, secret_value: str):
    """Encrypt + push secret into GitHub environment"""
    if not GITHUB_PAT:
        raise ValueError("GITHUB_PAT environment variable is not set")
    
    headers = {
        "Authorization": f"token {GITHUB_PAT}",
        "Accept": "application/vnd.github+json"
    }

    env_encoded = quote(env, safe="")
    requests.put(f"https://api.github.com/repos/{github_repo}/environments/{env_encoded}", headers=headers)

    url = f"https://api.github.com/repos/{github_repo}/environments/{env_encoded}/secrets/public-key"
    resp = requests.get(url, headers=headers)
    resp.raise_for_status()
    public_key = resp.json()

    pk = public.PublicKey(public_key["key"].encode("utf-8"), encoding.Base64Encoder())
    sealed_box = public.SealedBox(pk)
    encrypted_value = sealed_box.encrypt(secret_value.encode("utf-8"))
    encrypted_b64 = base64.b64encode(encrypted_value).decode("utf-8")

    put_url = f"https://api.github.com/repos/{github_repo}/environments/{env_encoded}/secrets/{secret_name}"
    put_data = {"encrypted_value": encrypted_b64, "key_id": public_key["key_id"]}
    put_resp = requests.put(put_url, headers=headers, json=put_data)
    put_resp.raise_for_status()


def generate_ssh_keypair(tenant: str) -> tuple[str, str]:
    """
    Generate RSA keypair in memory.
    Returns (private_key_content, public_key_str)
    """
    key = paramiko.RSAKey.generate(2048)
    
    # Write private key to in-memory buffer
    private_key_buffer = io.StringIO()
    key.write_private_key(private_key_buffer)
    private_key_content = private_key_buffer.getvalue()
    private_key_buffer.close()
    
    # Generate public key string
    public_key_str = f"{key.get_name()} {key.get_base64()} {tenant}@ec2"

    return private_key_content, public_key_str


def upload_pem_to_s3(s3_client, tenant: str, private_key_content: str) -> str:
    """
    Upload PEM key to S3 bucket.
    Returns S3 URI of the uploaded key.
    """
    key_path = f"ssh-keys/{tenant}/{tenant}_id_rsa.pem"
    
    try:
        s3_client.put_object(
            Bucket=S3_BUCKET_NAME,
            Key=key_path,
            Body=private_key_content.encode("utf-8"),
            ServerSideEncryption="AES256",
            ContentType="application/x-pem-file",
            Metadata={
                "tenant": tenant,
                "key-type": "ssh-rsa"
            }
        )
        return f"s3://{S3_BUCKET_NAME}/{key_path}"
    except ClientError as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to upload PEM key to S3: {str(e)}"
        )


def get_pem_from_s3(s3_client, tenant: str) -> str:
    """
    Retrieve PEM key from S3 bucket.
    Returns private key content.
    """
    key_path = f"ssh-keys/{tenant}/{tenant}_id_rsa.pem"
    
    try:
        response = s3_client.get_object(
            Bucket=S3_BUCKET_NAME,
            Key=key_path
        )
        return response["Body"].read().decode("utf-8")
    except ClientError as e:
        if e.response["Error"]["Code"] == "NoSuchKey":
            raise HTTPException(
                status_code=404,
                detail=f"PEM key not found for tenant: {tenant}"
            )
        raise HTTPException(
            status_code=500,
            detail=f"Failed to retrieve PEM key from S3: {str(e)}"
        )


def ensure_s3_bucket_exists(s3_client):
    """Ensure the S3 bucket for SSH keys exists"""
    try:
        s3_client.head_bucket(Bucket=S3_BUCKET_NAME)
    except ClientError as e:
        error_code = e.response.get("Error", {}).get("Code")
        if error_code == "404":
            # Bucket doesn't exist, create it
            try:
                if AWS_REGION == "us-east-1":
                    s3_client.create_bucket(Bucket=S3_BUCKET_NAME)
                else:
                    s3_client.create_bucket(
                        Bucket=S3_BUCKET_NAME,
                        CreateBucketConfiguration={"LocationConstraint": AWS_REGION}
                    )
                # Enable server-side encryption by default
                s3_client.put_bucket_encryption(
                    Bucket=S3_BUCKET_NAME,
                    ServerSideEncryptionConfiguration={
                        "Rules": [{
                            "ApplyServerSideEncryptionByDefault": {
                                "SSEAlgorithm": "AES256"
                            }
                        }]
                    }
                )
                # Block public access
                s3_client.put_public_access_block(
                    Bucket=S3_BUCKET_NAME,
                    PublicAccessBlockConfiguration={
                        "BlockPublicAcls": True,
                        "IgnorePublicAcls": True,
                        "BlockPublicPolicy": True,
                        "RestrictPublicBuckets": True
                    }
                )
            except ClientError as create_error:
                raise HTTPException(
                    status_code=500,
                    detail=f"Failed to create S3 bucket: {str(create_error)}"
                )
        else:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to access S3 bucket: {str(e)}"
            )


def ensure_security_group(ec2, tenant_name: str, vpc_id: str):
    sg_name = f"{tenant_name}-sg"
    try:
        resp = ec2.describe_security_groups(GroupNames=[sg_name])
        return resp["SecurityGroups"][0]["GroupId"]
    except ClientError:
        resp = ec2.create_security_group(
            GroupName=sg_name,
            Description=f"Tenant {tenant_name} SG",
            VpcId=vpc_id
        )
        sg_id = resp["GroupId"]
        ec2.authorize_security_group_ingress(
            GroupId=sg_id,
            IpPermissions=[
                {"IpProtocol": "tcp", "FromPort": 8000, "ToPort": 8000,
                 "IpRanges": [{"CidrIp": "0.0.0.0/0"}]},
                {"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22,
                 "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}
            ]
        )
        return sg_id


def launch_instance(ec2, tenant_name: str, sg_id: str, subnet_id: str, public_key: str):
    user_data_script = f"""#!/bin/bash
apt-get update -y
apt-get install -y python3-pip python3-venv git curl unzip
mkdir -p /home/ubuntu/.ssh
echo "{public_key}" >> /home/ubuntu/.ssh/authorized_keys
chmod 600 /home/ubuntu/.ssh/authorized_keys
chown -R ubuntu:ubuntu /home/ubuntu/.ssh
"""
    resp = ec2.run_instances(
        ImageId=UBUNTU_AMI,
        InstanceType="t2.medium",
        MinCount=1, MaxCount=1,
        NetworkInterfaces=[{
            "DeviceIndex": 0,
            "SubnetId": subnet_id,
            "AssociatePublicIpAddress": True,
            "Groups": [sg_id]
        }],
        TagSpecifications=[{
            "ResourceType": "instance",
            "Tags": [
                {"Key": "Name", "Value": f"anomaly-{tenant_name}"},
                {"Key": "Tenant", "Value": tenant_name}
            ]
        }],
        UserData=user_data_script
    )
    return resp["Instances"][0]["InstanceId"]


def wait_for_instance_running(ec2, instance_id: str):
    waiter = ec2.get_waiter("instance_running")
    waiter.wait(InstanceIds=[instance_id])
    desc = ec2.describe_instances(InstanceIds=[instance_id])
    inst = desc["Reservations"][0]["Instances"][0]
    return inst["InstanceId"], inst["PublicIpAddress"]


def commit_env_to_github(github_repo: str, branch_name: str, tenant: str, ip: str, openai_key: str, google_key: str):
    if not GITHUB_PAT:
        raise ValueError("GITHUB_PAT environment variable is not set")
    
    g = Github(GITHUB_PAT)
    repo = g.get_repo(github_repo)
    main_branch = repo.get_branch("master")

    try:
        repo.get_branch(branch_name)
    except GithubException:
        repo.create_git_ref(ref=f"refs/heads/{branch_name}", sha=main_branch.commit.sha)

    env_content = f"""TENANT_NAME={tenant}
INSTANCE_IP={ip}
FUNCTION_NAME=anomaly-{tenant}
OPENAI_API_KEY={openai_key}
GOOGLE_API_KEY={google_key}
"""
    path = f"tenants/{tenant}.env"
    try:
        repo.create_file(path, f"Add tenant {tenant} env", env_content, branch=branch_name)
    except GithubException:
        existing = repo.get_contents(path, ref=branch_name)
        repo.update_file(path, f"Update tenant {tenant} env", env_content, sha=existing.sha, branch=branch_name)

    return branch_name


# ---------- ENDPOINTS ----------
@app.get("/")
def root():
    """Health check endpoint"""
    return {"status": "healthy", "service": "Multi-Tenant EC2 Onboarding API"}


@app.get("/health")
def health():
    """Health check endpoint"""
    return {"status": "ok"}


@app.post("/onboard")
def onboard(req: TenantRequest):
    """
    Onboard a new tenant:
    1. Create EC2 instance
    2. Generate SSH keypair and store on S3
    3. Configure GitHub environment secrets
    4. Commit tenant config to GitHub
    """
    try:
        tenant = sanitize(req.tenant_name)
        branch_name = f"feature/{tenant}"
        env_name = f"tenant-{branch_name}"

        ec2 = get_ec2_client(req.aws_access_key, req.aws_secret_key)
        s3 = get_s3_client(req.aws_access_key, req.aws_secret_key)

        # Ensure S3 bucket exists for storing PEM keys
        ensure_s3_bucket_exists(s3)

        # Get default VPC and subnet
        vpcs = ec2.describe_vpcs(Filters=[{"Name": "isDefault", "Values": ["true"]}])
        if not vpcs["Vpcs"]:
            raise HTTPException(status_code=400, detail="No default VPC found in the region")
        vpc_id = vpcs["Vpcs"][0]["VpcId"]
        
        subnets = ec2.describe_subnets(Filters=[{"Name": "vpc-id", "Values": [vpc_id]}])
        if not subnets["Subnets"]:
            raise HTTPException(status_code=400, detail="No subnets found in the default VPC")
        subnet_id = subnets["Subnets"][0]["SubnetId"]

        # Generate SSH keypair (in memory)
        private_key, public_key = generate_ssh_keypair(tenant)
        
        # Upload PEM key to S3
        s3_key_path = upload_pem_to_s3(s3, tenant, private_key)

        # Create security group and launch instance
        sg_id = ensure_security_group(ec2, tenant, vpc_id)
        instance_id = launch_instance(ec2, tenant, sg_id, subnet_id, public_key)
        _, public_ip = wait_for_instance_running(ec2, instance_id)

        # Push secrets to GitHub environment
        push_secret_to_github_env(req.github_repo, env_name, "AWS_ACCESS_KEY_ID", req.aws_access_key)
        push_secret_to_github_env(req.github_repo, env_name, "AWS_SECRET_ACCESS_KEY", req.aws_secret_key)
        push_secret_to_github_env(req.github_repo, env_name, "INSTANCE_IP", public_ip)
        push_secret_to_github_env(req.github_repo, env_name, "OPENAI_API_KEY", req.openai_api_key)
        if req.google_api_key:
            push_secret_to_github_env(req.github_repo, env_name, "GOOGLE_API_KEY", req.google_api_key)
        push_secret_to_github_env(req.github_repo, env_name, "GH_PAT", GITHUB_PAT)
        push_secret_to_github_env(req.github_repo, env_name, "EC2_HOST", public_ip)
        push_secret_to_github_env(req.github_repo, env_name, "EC2_USER", "ubuntu")
        push_secret_to_github_env(req.github_repo, env_name, "EC2_SSH_KEY", private_key)
        push_secret_to_github_env(req.github_repo, env_name, "S3_PEM_KEY_PATH", s3_key_path)

        # Commit tenant config to GitHub
        branch = commit_env_to_github(req.github_repo, branch_name, tenant, public_ip, req.openai_api_key, req.google_api_key)

        return {
            "tenant": tenant,
            "github_repo": req.github_repo,
            "branch": branch,
            "instance_id": instance_id,
            "instance_ip": public_ip,
            "ssh_key_s3_path": s3_key_path,
            "environment": env_name,
            "note": "✅ EC2 launched. SSH key generated and stored on S3. GitHub secrets configured."
        }

    except (ClientError, BotoCoreError) as e:
        raise HTTPException(status_code=500, detail=f"AWS error: {str(e)}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Unexpected error: {str(e)}")


@app.get("/tenant/{tenant_name}/pem")
def get_tenant_pem_info(tenant_name: str, aws_access_key: str, aws_secret_key: str):
    """
    Get the S3 path for a tenant's PEM key.
    Note: The actual PEM key should be retrieved directly from S3 with proper credentials.
    """
    tenant = sanitize(tenant_name)
    s3_key_path = f"s3://{S3_BUCKET_NAME}/ssh-keys/{tenant}/{tenant}_id_rsa.pem"
    
    return {
        "tenant": tenant,
        "s3_pem_path": s3_key_path,
        "bucket": S3_BUCKET_NAME,
        "key": f"ssh-keys/{tenant}/{tenant}_id_rsa.pem"
    }


# Lambda handler for AWS Lambda deployment
def handler(event, context):
    """AWS Lambda handler using Mangum"""
    from mangum import Mangum
    asgi_handler = Mangum(app)
    return asgi_handler(event, context)
