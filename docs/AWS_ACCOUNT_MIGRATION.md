# CloudCost AWS Account Migration Runbook

Use this runbook when moving CloudCost's backend workload from one AWS account
to another, rotating to a different backend role, or rebuilding the vendor AWS
infrastructure.

This procedure is about CloudCost's AWS account. It does not require customer
access keys and does not move customer resources.

## Why an account move affects customers

Every customer role trust policy contains the exact CloudCost backend role ARN:

```text
arn:aws:iam::<CLOUDCOST_ACCOUNT_ID>:role/CloudCostBackendRole
```

An ARN contains its AWS account ID. After CloudCost moves accounts, existing
customer roles continue trusting the old ARN until their CloudFormation stacks
are updated. Merely changing `CLOUDCOST_BACKEND_ROLE_ARN` in the backend causes
existing connections to fail.

## Values that change and values that remain stable

| Value | Changes? | Notes |
|---|---:|---|
| CloudCost AWS account ID | Yes | Core reason for migration |
| `CLOUDCOST_BACKEND_ROLE_ARN` | Yes | Contains new vendor account ID |
| Backend workload role | Yes | Recreate in new vendor account |
| Backend role permissions | Recreate | Only assume known customer role name |
| Template S3 bucket | Usually | S3 bucket names are globally unique |
| `AWS_CLOUDFORMATION_TEMPLATE_URL` | Usually | Update if template moves |
| Customer AWS account | No | Customer owns it |
| Customer `CloudCostReadOnlyRole` ARN | No | Same customer account and role name |
| Customer External ID | No | Preserve database and stack parameter |
| `aws_connections` rows | No | Preserve database during move |
| JWT secret | No | Preserve unless intentionally rotating sessions |
| Analysis history | No | Preserve PostgreSQL data |

## Required inputs

Record these before beginning:

```text
OLD_CLOUDCOST_ACCOUNT_ID=
OLD_BACKEND_ROLE_ARN=
OLD_TEMPLATE_URL=

NEW_CLOUDCOST_ACCOUNT_ID=
NEW_BACKEND_ROLE_ARN=
NEW_TEMPLATE_BUCKET=
NEW_TEMPLATE_URL=
```

Export a list of connected customer accounts and roles from PostgreSQL. Treat
this as sensitive tenant metadata:

```sql
SELECT customer_id, aws_account_id, role_arn, status, last_verified_at
FROM aws_connections
WHERE status = 'connected'
ORDER BY customer_id;
```

Do not export password hashes, JWTs, local AWS keys, or External IDs into a
ticket or spreadsheet. External IDs should remain in the database and be used
only by the application/stack update workflow.

## Recreate the local-development AWS infrastructure with AWS CLI

This section is the corrected, parameterized version of the commands used for
the original development account. Run it while authenticated to the **new
CloudCost-owned AWS account**, not a customer account.

The commands assume:

- AWS CLI is authenticated as an IAM user that is allowed to administer IAM and
  S3 during bootstrap.
- The current caller is an IAM user. If the caller uses IAM Identity Center or
  another assumed role, use that role ARN in the backend trust policy instead
  of `aws iam get-user`.
- The repository is available locally and contains
  `cloudcost-template-readonly-policy-v1.yaml`.
- The selected bucket name is globally unique.

Do not paste access keys into documentation, chat, source control, or shell
history. Configure the AWS CLI separately and confirm the target account first:

```bash
aws sts get-caller-identity
aws iam get-user
```

### 1. Define reusable variables

Run these from the repository root. Change `TEMPLATE_BUCKET` if the generated
name is already taken:

```bash
set -euo pipefail

export AWS_REGION="us-east-1"
export AWS_ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
export LOCAL_USER_NAME="$(aws iam get-user --query 'User.UserName' --output text)"
export LOCAL_USER_ARN="$(aws iam get-user --query 'User.Arn' --output text)"
export BACKEND_ROLE_NAME="CloudCostBackendRole"
export BACKEND_ROLE_ARN="arn:aws:iam::${AWS_ACCOUNT_ID}:role/${BACKEND_ROLE_NAME}"
export CUSTOMER_ROLE_NAME="CloudCostReadOnlyRole"
export TEMPLATE_BUCKET="cloudcost-templates-dev-${AWS_ACCOUNT_ID}"
export TEMPLATE_KEY="cloudcost-template-readonly-policy-v1.yaml"
export TEMPLATE_FILE="$(pwd)/cloudcost-template-readonly-policy-v1.yaml"
export TEMPLATE_URL="https://${TEMPLATE_BUCKET}.s3.amazonaws.com/${TEMPLATE_KEY}"

printf 'Account: %s\nLocal user: %s\nBackend role: %s\nTemplate URL: %s\n' \
  "$AWS_ACCOUNT_ID" "$LOCAL_USER_ARN" "$BACKEND_ROLE_ARN" "$TEMPLATE_URL"
```

Stop if the account ID is not the intended new CloudCost account.

### 2. Create the backend-role trust policy

The local development backend begins as the dedicated local IAM user, so the
backend role trusts only that user:

```bash
cat > backend-trust-policy.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AllowLocalCloudCostDeveloper",
      "Effect": "Allow",
      "Principal": {
        "AWS": "${LOCAL_USER_ARN}"
      },
      "Action": "sts:AssumeRole"
    }
  ]
}
EOF
```

Create the role on a new account:

```bash
aws iam create-role \
  --role-name "$BACKEND_ROLE_NAME" \
  --assume-role-policy-document file://backend-trust-policy.json
```

If the role already exists, update rather than recreate it:

```bash
aws iam update-assume-role-policy \
  --role-name "$BACKEND_ROLE_NAME" \
  --policy-document file://backend-trust-policy.json
```

Do not attach `AdministratorAccess` or `ReadOnlyAccess` to this role.

### 3. Allow the local user to assume the backend role

```bash
cat > user-assume-backend-policy.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AssumeCloudCostBackendRole",
      "Effect": "Allow",
      "Action": "sts:AssumeRole",
      "Resource": "${BACKEND_ROLE_ARN}"
    }
  ]
}
EOF

aws iam put-user-policy \
  --user-name "$LOCAL_USER_NAME" \
  --policy-name AssumeCloudCostBackendRole \
  --policy-document file://user-assume-backend-policy.json
```

The trust policy and identity policy are both required. One without the other
is insufficient.

### 4. Allow the backend role to assume customer roles

```bash
cat > backend-assume-customer-policy.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AssumeCustomerReadOnlyRoles",
      "Effect": "Allow",
      "Action": "sts:AssumeRole",
      "Resource": "arn:aws:iam::*:role/${CUSTOMER_ROLE_NAME}"
    }
  ]
}
EOF

aws iam put-role-policy \
  --role-name "$BACKEND_ROLE_NAME" \
  --policy-name AssumeCustomerReadOnlyRoles \
  --policy-document file://backend-assume-customer-policy.json
```

Confirm the role has the expected inline policy and no broad managed policies:

```bash
aws iam list-role-policies --role-name "$BACKEND_ROLE_NAME"
aws iam list-attached-role-policies --role-name "$BACKEND_ROLE_NAME"
```

Expected inline policy:

```text
AssumeCustomerReadOnlyRoles
```

The attached managed-policy list should be empty. If an earlier experiment
attached AdministratorAccess, remove it:

```bash
aws iam detach-role-policy \
  --role-name "$BACKEND_ROLE_NAME" \
  --policy-arn arn:aws:iam::aws:policy/AdministratorAccess
```

### 5. Verify the first role hop

```bash
aws sts assume-role \
  --role-arn "$BACKEND_ROLE_ARN" \
  --role-session-name cloudcost-bootstrap-test \
  --query 'AssumedRoleUser.Arn' \
  --output text
```

Expected shape:

```text
arn:aws:sts::<NEW_ACCOUNT_ID>:assumed-role/CloudCostBackendRole/cloudcost-bootstrap-test
```

Do not export the returned temporary credentials for this test; only the
assumed-role ARN is queried.

### 6. Validate the customer CloudFormation template

```bash
test -f "$TEMPLATE_FILE"

aws cloudformation validate-template \
  --template-body "file://${TEMPLATE_FILE}"
```

The template must expose these parameters:

```text
CloudCostBackendRoleArn
ExternalId
RoleName
```

### 7. Create the S3 template bucket

`us-east-1` is special: do not pass `LocationConstraint=us-east-1`.

```bash
aws s3api create-bucket \
  --bucket "$TEMPLATE_BUCKET" \
  --region us-east-1
```

For a different region, use:

```bash
export AWS_REGION="eu-west-1"

aws s3api create-bucket \
  --bucket "$TEMPLATE_BUCKET" \
  --region "$AWS_REGION" \
  --create-bucket-configuration "LocationConstraint=${AWS_REGION}"
```

Do not use placeholder text such as `YOUR_REGION` as a literal CLI value.

### 8. Upload the exact versioned template

```bash
aws s3 cp "$TEMPLATE_FILE" "s3://${TEMPLATE_BUCKET}/${TEMPLATE_KEY}" \
  --content-type application/yaml
```

The valid command is `aws s3 cp <source> <destination>`. Omitting `cp` causes
the AWS CLI `invalid choice` error.

### 9. Allow public read for only the template object

The current Quick Create implementation requires CloudFormation to fetch the
S3 object through its HTTPS URL. Disable the bucket-level public-policy blocks
for this dedicated template bucket:

```bash
aws s3api put-public-access-block \
  --bucket "$TEMPLATE_BUCKET" \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=false,RestrictPublicBuckets=false
```

Keep ACLs blocked. Public access is granted only through the exact bucket-policy
resource below:

```bash
cat > bucket-policy.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "PublicReadCloudCostTemplateV1",
      "Effect": "Allow",
      "Principal": "*",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::${TEMPLATE_BUCKET}/${TEMPLATE_KEY}"
    }
  ]
}
EOF

aws s3api put-bucket-policy \
  --bucket "$TEMPLATE_BUCKET" \
  --policy file://bucket-policy.json
```

Verify the object metadata and URL:

```bash
aws s3api head-object \
  --bucket "$TEMPLATE_BUCKET" \
  --key "$TEMPLATE_KEY"

curl --fail --silent --show-error "$TEMPLATE_URL" | head
```

The first line should be the CloudFormation template, not XML/HTML error text.

### 10. Configure and recreate the local application

Put these generated values into the project `.env`:

```env
CLOUDCOST_BACKEND_ROLE_ARN=arn:aws:iam::<NEW_ACCOUNT_ID>:role/CloudCostBackendRole
AWS_CLOUDFORMATION_TEMPLATE_URL=https://<NEW_BUCKET>.s3.amazonaws.com/cloudcost-template-readonly-policy-v1.yaml
AWS_DEFAULT_REGION=us-east-1
```

For the current local Docker mode, add the dedicated CloudCost operator
credential separately as `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`. Never
use customer credentials. If temporary credentials are used, also set
`AWS_SESSION_TOKEN`.

Recreate the containers so Compose applies the new account configuration:

```bash
docker compose up -d --build --force-recreate backend frontend
```

Confirm only that credentials are present; do not print them:

```bash
docker compose exec -T backend python -c \
"import os; print({'access_key': bool(os.getenv('AWS_ACCESS_KEY_ID')), 'secret_key': bool(os.getenv('AWS_SECRET_ACCESS_KEY'))})"
```

Confirm the injected bootstrap identity:

```bash
docker compose exec -T backend python -c \
"import boto3; print(boto3.client('sts').get_caller_identity())"
```

Finally, test through `/connect-aws`. The backend will perform both role hops.
If verification fails, inspect:

```bash
docker compose logs --tail=100 backend
```

### 11. Remove generated policy files

The generated JSON files contain account identifiers and trust relationships,
but no secrets. Remove them from the working directory after the commands
succeed, or store reviewed versions in a dedicated infrastructure-as-code
directory:

```bash
rm -f \
  backend-trust-policy.json \
  user-assume-backend-policy.json \
  backend-assume-customer-policy.json \
  bucket-policy.json
```

Never remove or overwrite `.env` as part of this cleanup command.

## Phase 1 — Prepare the new CloudCost AWS account

### 1. Create `CloudCostBackendRole`

Create the role in the new vendor account. Production trust depends on the
runtime:

- ECS: trust `ecs-tasks.amazonaws.com` and set it as the task role.
- EC2: use an instance profile.
- EKS: use the cluster's workload-identity/IRSA configuration.
- Local development: allow only a dedicated developer bootstrap principal.

Example ECS trust policy:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Service": "ecs-tasks.amazonaws.com"
      },
      "Action": "sts:AssumeRole"
    }
  ]
}
```

Attach only this customer-role assumption policy:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AssumeCustomerCloudCostRoles",
      "Effect": "Allow",
      "Action": "sts:AssumeRole",
      "Resource": "arn:aws:iam::*:role/CloudCostReadOnlyRole"
    }
  ]
}
```

Never attach `AdministratorAccess` or AWS-managed `ReadOnlyAccess`.

### 2. Attach the role to the new backend runtime

For ECS, distinguish execution role from task role:

- Execution role: lets ECS pull images/write logs.
- Task role: becomes boto3's AWS identity and must be
  `CloudCostBackendRole`.

Verify from inside the deployed backend:

```bash
python -c "import boto3; print(boto3.client('sts').get_caller_identity())"
```

Expected:

```text
arn:aws:sts::<NEW_ACCOUNT_ID>:assumed-role/CloudCostBackendRole/...
```

Do not proceed until this is correct.

### 3. Host the versioned template

Create a dedicated S3 bucket in the new account, then upload the repository's
root `cloudcost-template-readonly-policy-v1.yaml`:

```bash
aws s3 cp cloudcost-template-readonly-policy-v1.yaml \
  s3://NEW_TEMPLATE_BUCKET/cloudcost-template-readonly-policy-v1.yaml
```

For the current Quick Create implementation, permit public read to only that
object:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "PublicReadCloudCostTemplateV1",
      "Effect": "Allow",
      "Principal": "*",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::NEW_TEMPLATE_BUCKET/cloudcost-template-readonly-policy-v1.yaml"
    }
  ]
}
```

Verify the standard S3 HTTPS URL returns YAML. Do not use an S3 website URL,
GitHub raw URL, or authenticated CloudCost API route.

### 4. Validate the template before customer use

At minimum:

- Confirm template syntax with CloudFormation validation.
- Confirm only explicit read actions are present.
- Confirm `Principal` comes from `CloudCostBackendRoleArn`.
- Confirm `sts:ExternalId` is required.
- Confirm output name remains `RoleArn`.
- Confirm default role name remains `CloudCostReadOnlyRole`.
- Confirm template version remains immutable. Publish changes as v2 rather than
  silently replacing v1 after customers depend on it.

## Phase 2 — Update CloudCost application configuration

Update deployment secrets/configuration:

```env
CLOUDCOST_BACKEND_ROLE_ARN=arn:aws:iam::<NEW_ACCOUNT_ID>:role/CloudCostBackendRole
AWS_CLOUDFORMATION_TEMPLATE_URL=https://NEW_TEMPLATE_BUCKET.s3.amazonaws.com/cloudcost-template-readonly-policy-v1.yaml
AWS_DEFAULT_REGION=us-east-1
```

Preserve:

- `DATABASE_URL` and PostgreSQL data.
- `JWT_SECRET` unless forcing all users to sign in again.
- OpenRouter settings.
- Customer External IDs and connection rows.

Deploy/recreate the backend and confirm `/api/health` before changing any
customer stacks.

Important: once the backend switches to the new role, customers that still
trust only the old role will fail verification/scanning. Plan the cutover.

## Phase 3 — Update existing customer stacks

### Preferred MVP procedure: customer updates the existing stack

For each connected customer:

1. Open AWS CloudFormation in the customer's account.
2. Select stack `CloudCostReadOnlyRole`.
3. Choose **Update**.
4. Use the current/new versioned template URL.
5. Set `CloudCostBackendRoleArn` to the new backend role ARN.
6. Preserve the existing `ExternalId` parameter.
7. Preserve `RoleName=CloudCostReadOnlyRole`.
8. Acknowledge named IAM resource changes.
9. Complete the update and wait for `UPDATE_COMPLETE`.
10. Retry CloudCost verification/scan.

CLI equivalent when operating in the customer account:

```bash
aws cloudformation update-stack \
  --stack-name CloudCostReadOnlyRole \
  --template-url "https://NEW_TEMPLATE_BUCKET.s3.amazonaws.com/cloudcost-template-readonly-policy-v1.yaml" \
  --parameters \
    ParameterKey=CloudCostBackendRoleArn,ParameterValue="arn:aws:iam::<NEW_ACCOUNT_ID>:role/CloudCostBackendRole" \
    ParameterKey=ExternalId,UsePreviousValue=true \
    ParameterKey=RoleName,UsePreviousValue=true \
  --capabilities CAPABILITY_NAMED_IAM
```

Do not generate a new External ID during a simple vendor-account migration.
The application will continue sending the stored External ID, so replacing it
only in CloudFormation would break the connection.

### New customers during migration

Quick Create links are built from the currently deployed environment values.
After the application points to the new backend role, all new customer stacks
will trust the new account automatically.

Do not run old and new application versions against the same onboarding domain
unless their Quick Create URLs are coordinated.

### Optional low-downtime strategy

The v1 template accepts one backend role ARN and therefore cannot trust old and
new roles simultaneously. For a future low-downtime migration, publish a v2
template that temporarily accepts both principals, update all customer stacks,
move traffic to the new backend role, then publish/finalize a template that
removes the old principal.

This is a planned migration enhancement, not implemented by the current app.

## Phase 4 — Validate every customer connection

For each migrated customer:

1. Use the stored role ARN and External ID from the backend—not copied values in
   tickets.
2. Call the same `get_customer_session` path used by production.
3. Run `GetCallerIdentity`.
4. Confirm returned `Account` equals `aws_connections.aws_account_id`.
5. Run `DescribeRegions`.
6. Perform a small supported inventory scan.
7. Update `last_verified_at` through the normal verification endpoint.

Success criteria:

- No customer role trusts the old vendor role.
- Every connected account can be assumed by the new backend role with its
  existing External ID.
- No duplicate AWS account IDs exist.
- Analysis history remains visible.
- New Quick Create links reference the new role and template URL.

## Phase 5 — Retire old infrastructure

Only after all customers are migrated and an agreed rollback window has passed:

1. Export a final list of customer stacks still referencing the old role.
2. Confirm the count is zero.
3. Remove traffic from the old backend runtime.
4. Disable old bootstrap credentials.
5. Detach policies from the old backend role.
6. Delete the old backend role.
7. Retain or archive the old template bucket according to retention policy.
8. Remove public access from obsolete template objects.
9. Update internal diagrams, incident runbooks, and secrets inventory.

Never delete the old role first. Doing so disconnects every customer that has
not updated its stack.

## Rollback

If the new backend fails before customer stacks are updated:

1. Restore `CLOUDCOST_BACKEND_ROLE_ARN` to the old role.
2. Restore the old backend workload deployment.
3. Restore the old template URL for new onboarding.
4. Recreate/redeploy the backend.

If some customer stacks already trust the new role, those customers must be
tracked separately. With the single-principal v1 template, switching the app
back to the old role disconnects customers already migrated to the new role.
This is why a staged dual-principal template is preferable for a production
migration with many customers.

## Migration checklist

### Preparation

- [ ] New vendor AWS account is secured with MFA/organization controls.
- [ ] New backend role exists with least privilege.
- [ ] Runtime actually assumes the new backend role.
- [ ] Versioned template is uploaded to S3 and readable.
- [ ] Database and secrets backups are complete.
- [ ] Connected customer inventory is exported securely.
- [ ] Customer communication and maintenance window are prepared.

### Cutover

- [ ] Application environment uses new backend role ARN.
- [ ] Application environment uses correct template URL.
- [ ] New customer onboarding creates the expected trust policy.
- [ ] Existing customer stacks are updated without changing External IDs.
- [ ] Each account passes identity and inventory verification.

### Cleanup

- [ ] No customer stack references the old backend role.
- [ ] Old access keys are disabled/deleted.
- [ ] Old backend role is retired after rollback window.
- [ ] Obsolete S3 public objects are removed or made private.
- [ ] Documentation and architecture diagrams are updated.
