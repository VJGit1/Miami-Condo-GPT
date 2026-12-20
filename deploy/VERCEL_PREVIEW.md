# Deploy a protected Condo GPT preview

The preview runs Flask on Vercel and queries PostgreSQL hosted on Neon. Vercel can't reach the PostgreSQL server on your laptop. To use your existing data, copy the approved analytics columns into Neon once. Your local database remains the source and changes there require a new export to appear in the preview.

An authorized visitor types a question in the browser. Flask calls OpenAI with the question and relevant schema and results, runs the resulting SQL using a read-only database role, and returns an answer, table, or chart. OpenAI usage counts toward the account that owns your preview key.

## 1. Create the hosted database

1. Create a [Neon project](https://console.neon.tech/) and choose a region near the Vercel Function region. Use an empty database for this exercise.
2. In Neon, open **Connect** and select the database, its owner role, and the **direct** connection. From the repository root, connect using the owner, host, and database from that dialog. Enter the owner password when prompted. [Neon psql guide](https://neon.com/docs/connect/query-with-psql-editor)

   ~~~powershell
   psql -W -v ON_ERROR_STOP=1 'postgresql://OWNER@DIRECT_HOST/DATABASE?sslmode=require'
   ~~~

3. In psql, create the app login and set its generated password using the hidden prompt. Then create the four hosted tables. A role created with SQL in Neon starts without the privileges automatically given to roles created in its console. The schema grants this role `SELECT` on the four analytics tables. [Neon database roles](https://neon.com/docs/manage/roles)

   ~~~sql
   CREATE ROLE condo_preview LOGIN;
   \password condo_preview
   \i deploy/schema.sql
   \q
   ~~~

### Populate the database

**Use your existing condo sales data.** Run the following from the repository root. Replace the local placeholders using your existing PostgreSQL settings and enter its password when prompted. The export reads only the four analytics tables, omits owner, buyer, and seller fields, blanks exact unit numbers, and assigns fresh sale IDs. It includes building addresses, dates, and sale prices. Use this path after confirming those fields are approved for the hosted preview and its OpenAI calls.

~~~powershell
New-Item -ItemType Directory -Force generated/preview-data
psql -W -h localhost -p 5432 -U LOCAL_READER -d LOCAL_DATABASE -f deploy/export-preview-data.psql
~~~

Check the four `COPY` counts in the command output. Then run the import using the **direct Neon owner** connection. Review the counts again. The CSVs stay under the Git-ignored `generated/` folder.

~~~powershell
psql -W -v ON_ERROR_STOP=1 'postgresql://OWNER@DIRECT_HOST/DATABASE?sslmode=require' -f deploy/import-preview-data.psql
~~~

**Use fictional data instead** if you want to practice without transferring sales records. In the Neon owner psql session, run `\i deploy/demo.sql` after creating the schema. This loads three fictional buildings and eleven synthetic sales.

### Verify the app login

In Neon, open **Connect** and enable **Connection pooling**. Record the pooled hostname, which contains `-pooler`. Test the new login before giving Vercel the URI. [Neon connection pooling](https://neon.com/docs/connect/connection-pooling)

~~~powershell
psql -W 'postgresql://condo_preview@POOLER_HOST/DATABASE?sslmode=require'
~~~

~~~sql
SELECT current_user, count(*) FROM public.core_condosale;
SELECT has_table_privilege(current_user, 'public.core_condosale', 'INSERT') AS can_insert,
       has_table_privilege(current_user, 'public.core_condosale', 'UPDATE') AS can_update,
       has_table_privilege(current_user, 'public.core_condosale', 'DELETE') AS can_delete;
\q
~~~

Expect `condo_preview`, the imported sales count, and three false values. The fictional data has **11** sales. Build the app URI as `postgresql://condo_preview:PASSWORD@POOLER_HOST/DATABASE?sslmode=require`. A generated URL-safe password avoids special characters in the URI. Use this credential in Vercel and keep the owner credential for database setup.

## 2. Create the Vercel project and protect it first

From the repository root in PowerShell, substitute a unique project name.

~~~powershell
npx vercel@latest login
npx vercel@latest project create condo-gpt-preview
npx vercel@latest link --project condo-gpt-preview
~~~

Open the project dashboard and check that the root directory is the repository root. The repo sets the **Flask** preset in `vercel.json`, uses Python 3.12, and exposes the app through `app.py`. Vercel installs the runtime dependencies from `requirements.txt`. Leave custom build and output settings blank. [Flask on Vercel](https://vercel.com/docs/frameworks/backend/flask)

In **Settings → Deployment Protection**, enable **Vercel Authentication** with **All Deployments**. This protects the project's Production URL as well as its Preview URLs. Confirm the setting before uploading the app. [Vercel Deployment Protection](https://vercel.com/docs/deployment-protection)

Vercel assigns a new project's first deployment to **Production**, even when you omit `--prod`. Bootstrap with the protected, unconfigured app. Leave Production variables empty. After signing in, the homepage should open and `/healthz` should return 503 while configuration is absent. [Vercel environments](https://vercel.com/docs/deployments/environments#first-deployment)

~~~powershell
npx vercel@latest deploy --logs
~~~

## 3. Add Preview secrets and deploy

In **Settings → Environment Variables**, add these three variables to **Preview**.

| Variable | Value |
| --- | --- |
| `DATABASE_URL` | The pooled TLS URI for `condo_preview` from step 1 |
| `OPENAI_API_KEY` | An OpenAI key for this demo project with access to `gpt-4o-mini` |
| `FLASK_SECRET` | A fresh random value. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(32))"` |

Paste the values into the dashboard. The CLI excludes local env files, and the Vercel app runs the restricted demo profile on every deployment. Redeploy to use the Preview configuration. [Vercel environment variables](https://vercel.com/docs/environment-variables)

~~~powershell
npx vercel@latest deploy --target=preview --logs
~~~

In the dashboard, check that this deployment is labeled **Preview**. Use its deployment URL for the checks below.

## 4. Verify access, SQL, and AI

1. Open the preview URL in a private browser window while signed out. Expect a Vercel sign-in screen. Open it again while signed in with project access and confirm the page loads.
2. Open `/healthz` on that URL. Expect HTTP 200 and `"status": "ready"`. This checks PostgreSQL and whether the OpenAI key is configured. It makes no OpenAI call.
3. Ask **“Which two buildings had the most sales in 2023? Show the building and sale count.”** For the fictional data, expect **Demo Harbor Point (4)** and **Demo Palm View (3)**. For imported sales, compare with the baseline SQL below.
4. Ask **“Chart those two sale counts.”** Expect the same buildings and counts in a bar chart.
5. In the Vercel dashboard, inspect the function logs for both requests. Compare the first request with a follow-up. If you share the URL, grant access to the people you intend to let use the demo.

| Symptom | Check next |
| --- | --- |
| Build can't find Flask or the entry point | Verify the Flask preset, the root directory, and the Python runtime in the build log. |
| `/healthz` reports `"database": "missing"` | Check that `DATABASE_URL` is assigned to Preview and that you opened the latest Preview URL. |
| `/healthz` reports `"database": "unavailable"` | Test the pooled URI with psql and confirm that the four analytics tables exist in the selected database. |
| The page loads but submitting a question fails | Check runtime logs for an OpenAI authentication, access, quota, or timeout error. Health only verifies that the key is present. |

### Baseline SQL for the ranking check

~~~sql
SELECT b.alt_name, COUNT(*) AS sale_count
FROM public.core_condosale AS s
JOIN public.core_condounit AS u ON u.id = s.condo_unit_id
JOIN public.core_condobuilding AS b ON b.id = u.building_id
WHERE b.approved AND NOT u.blacklist AND NOT s.blacklist
  AND s.closing_date >= DATE '2023-01-01' AND s.closing_date < DATE '2024-01-01'
GROUP BY b.id, b.alt_name
ORDER BY sale_count DESC, b.alt_name
LIMIT 2;
~~~
