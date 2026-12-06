# Careerly database design (CAR-2)

## 1. Purpose and scope

This document describes the relational database design for Careerly, using Python, Flask and MySQL. The team has reviewed the six-table ERD and was happy with it. That review does not imply approval of every additional recommendation in this document. The six-table schema is implemented in hosted MySQL, and every table is in use: accounts, applications (create, edit, delete, notes, stars, status), interviews, the dashboard, CV text and skills, and the AI results described in [AI features](../ai/ai-features.md). The verification records below say what was tested and how.

The core tracker comprises User, Company, JobApplication and Interview. UserSkill holds manual and CV-extracted skills; AIAnalysis stores results for interview preparation, missing-skills analysis and CV matching. See [AI features](../ai/ai-features.md).

## 2. Entities

| Entity | Purpose |
| --- | --- |
| User | Account identity, contact details and optional CV text. |
| UserSkill | A user's individual manual or CV-extracted skills. |
| Company | Employer details shared by application records. |
| JobApplication | A user's tracked opportunity, progress and job details. |
| Interview | A scheduled interview associated with an application. |
| AIAnalysis | A saved AI result associated with an application. |

## 3. Attribute definitions

Names, lengths and types follow the attached ERD. `NULL` annotations mean nullable; fields without that annotation are NOT NULL, as agreed by the team. All primary keys use signed `INT AUTO_INCREMENT`; all foreign keys use matching signed `INT`. Required fields without a default must be supplied when inserting a record. `None specified` means no explicit database default is defined. The team agreed that Flask supplies UTC DATETIME values without database timestamp defaults and updates JobApplication.updated_at whenever an application changes. Rules requested for CAR-2 but absent from the diagram are identified in the review notes.

### User

| Attribute | MySQL type | PK/FK | Nullable | Default/constraint | Description |
| --- | --- | --- | --- | --- | --- |
| user_id | INT | PK | No | AUTO_INCREMENT | Account identifier. |
| name | VARCHAR(100) | - | No | None specified | User display name. |
| email | VARCHAR(255) | - | No | UNIQUE; no default specified | Account email address. |
| password_hash | VARCHAR(255) | - | No | Hash only; no default specified | Password hash, never a plaintext password. |
| phone_number | VARCHAR(30) | - | Yes | None specified | Optional contact number; text preserves formatting. |
| created_at | DATETIME | - | No | None specified | Account creation date and time. |
| cv_text | TEXT | - | Yes | None specified | Text read from the uploaded CV; used by the AI features. |

### UserSkill

| Attribute | MySQL type | PK/FK | Nullable | Default/constraint | Description |
| --- | --- | --- | --- | --- | --- |
| user_skill_id | INT | PK | No | AUTO_INCREMENT | Skill record identifier. |
| user_id | INT | FK -> User.user_id | No | None specified | Owner of this skill. |
| skill_name | VARCHAR(100) | - | No | UNIQUE (user_id, skill_name); no default specified | Name of the skill. |
| source | VARCHAR(20) | - | No | Allowed: ai_extracted, manual; no default specified | How the skill was added. |
| created_at | DATETIME | - | No | None specified | Skill record creation date and time. |

### Company

| Attribute | MySQL type | PK/FK | Nullable | Default/constraint | Description |
| --- | --- | --- | --- | --- | --- |
| company_id | INT | PK | No | AUTO_INCREMENT | Company identifier. |
| name | VARCHAR(150) | - | No | None specified | Employer name. |
| website_url | VARCHAR(500) | - | Yes | None specified | Optional employer website. |

### JobApplication

| Attribute | MySQL type | PK/FK | Nullable | Default/constraint | Description |
| --- | --- | --- | --- | --- | --- |
| application_id | INT | PK | No | AUTO_INCREMENT | Application identifier. |
| user_id | INT | FK -> User.user_id | No | None specified | User tracking the opportunity. |
| company_id | INT | FK -> Company.company_id | No | None specified | Employer for the opportunity. |
| job_title | VARCHAR(150) | - | No | None specified | Advertised role title. |
| location | VARCHAR(150) | - | Yes | None specified | Job location. |
| work_type | VARCHAR(20) | - | Yes | None specified; the app allows onsite, hybrid, remote | Working arrangement. |
| opportunity_type | VARCHAR(20) | - | No | None specified; the app allows internship, graduate job | Opportunity category. |
| status | VARCHAR(30) | - | No | DEFAULT 'Saved'; allowed: Saved, Applied, Interview, Offer, Rejected, Withdrawn | Current tracking stage. |
| job_url | VARCHAR(500) | - | Yes | None specified | Link to the job advertisement. |
| closing_date | DATE | - | Yes | None specified | Application deadline. |
| follow_up_date | DATE | - | Yes | NULL | Now used as the star: a date (the day it was starred) means starred, NULL means not. Added by migration 002 as a follow-up date. |
| applied_at | DATE | - | Yes | None specified | Date the user applied; no time component. |
| salary_text | VARCHAR(100) | - | Yes | None specified | Salary wording or range; not a numeric amount. |
| notes | TEXT | - | Yes | None specified | User notes about the application. |
| created_at | DATETIME | - | No | None specified | Tracking record creation date and time. |
| updated_at | DATETIME | - | No | None specified | Most recent tracking record update time. |
| job_ad_text | TEXT | - | Yes | None specified | The job advert text; the AI match score and interview prep read it. |

### Interview

| Attribute | MySQL type | PK/FK | Nullable | Default/constraint | Description |
| --- | --- | --- | --- | --- | --- |
| interview_id | INT | PK | No | AUTO_INCREMENT | Interview identifier. |
| application_id | INT | FK -> JobApplication.application_id | No | None specified | Application this interview belongs to. |
| scheduled_at | DATETIME | - | No | None specified | Scheduled interview date and time. |
| interview_type | VARCHAR(30) | - | No | None specified; the app allows online, phone, technical, onsite | Interview format. |
| venue_or_link | VARCHAR(500) | - | Yes | None specified | Physical venue or online meeting URL. |
| notes | TEXT | - | Yes | None specified | Preparation or follow-up notes. |
| outcome | VARCHAR(30) | - | Yes | None specified; the app allows Pending, Passed, Failed (NULL is shown as Pending) | Recorded interview result. |

### AIAnalysis

| Attribute | MySQL type | PK/FK | Nullable | Default/constraint | Description |
| --- | --- | --- | --- | --- | --- |
| analysis_id | INT | PK | No | AUTO_INCREMENT | Saved analysis identifier. |
| application_id | INT | FK -> JobApplication.application_id | No | None specified | Application analysed. |
| analysis_type | VARCHAR(30) | - | No | Allowed: interview_prep, missing_skills, cv_match; no default specified | Kind of generated result. |
| result_text | TEXT | - | No | None specified | Saved generated analysis content. |
| match_score | INT | - | Conditional | 0-100 for cv_match; NULL for other types; no default specified | Integer CV match score; required for cv_match. |
| created_at | DATETIME | - | No | None specified | Analysis generation/save date and time. |

### Confirmed CAR-2 design rules

These rules are requirements supplied for CAR-2. The reported teammate review covers the six-table ERD; it does not establish separate approval of every rule or recommendation omitted from the diagram.

- User.email is unique. UserSkill has a combined unique constraint on (user_id, skill_name), not a global unique skill name.
- UserSkill.source permits only `ai_extracted` or `manual`. Refreshing CV-extracted skills must preserve manually added skills and avoid duplicate (user_id, skill_name) pairs. If extraction finds a manual skill, keep the manual record.
- JobApplication.status defaults to `Saved` and permits only `Saved`, `Applied`, `Interview`, `Offer`, `Rejected` or `Withdrawn`.
- AIAnalysis.analysis_type permits only `interview_prep`, `missing_skills` or `cv_match`. For `cv_match`, match_score must be a non-NULL integer from 0 to 100 inclusive. For either other type, match_score must be NULL.
- Passwords must be stored as hashes in password_hash.
- Saved AI results reflect the inputs at generation time. Changed CV text, skills or job details require a new analysis; existing saved results must not be silently treated as current or overwritten by a refresh. Optional input provenance is discussed under Future considerations.

## 4. Relationships

Every relationship is one-to-many: a parent can have zero or many children, and each child belongs to exactly one parent. All five foreign keys are NOT NULL.

| Parent | Child | Actual foreign key | Cardinality |
| --- | --- | --- | --- |
| User | UserSkill | UserSkill.user_id -> User.user_id | 1 -> 0..many |
| User | JobApplication | JobApplication.user_id -> User.user_id | 1 -> 0..many |
| Company | JobApplication | JobApplication.company_id -> Company.company_id | 1 -> 0..many |
| JobApplication | Interview | Interview.application_id -> JobApplication.application_id | 1 -> 0..many |
| JobApplication | AIAnalysis | AIAnalysis.application_id -> JobApplication.application_id | 1 -> 0..many |

Multiple interviews and analyses may belong to the same application. No uniqueness constraint on their application_id is proposed.

## 5. Agreed deletion rules

The user reports that the team agreed all five actions below. Migration 001 defines them and was applied on 3 November 2026, as reported by the user. The approved deletion behaviour was included in the successful hosted CAR-158 verification recorded below.

| Foreign key | Agreed parent deletion action | Effect |
| --- | --- | --- |
| UserSkill.user_id | CASCADE | Deleting a user deletes their skills. |
| JobApplication.user_id | CASCADE | Deleting a user deletes their applications and, through the application relationships below, their interviews and analyses. |
| JobApplication.company_id | RESTRICT | A company referenced by any application cannot be deleted. |
| Interview.application_id | CASCADE | Deleting an application deletes its interviews. |
| AIAnalysis.application_id | CASCADE | Deleting an application deletes its AI analyses. |

Deleting an application does not delete its company. A company with no remaining applications may be deleted. User deletion does not delete companies.

## 6. ERD

The [editable ERD source](careerly-erd.svg) and the rendered diagram include the nullable follow-up date from migration 002.

![Careerly relational database ERD](careerly-erd.png)

## 7. Review notes and decisions

### How the code uses the schema

- models.py maps all six tables with SQLAlchemy, matching migrations 001 and 002 exactly; the app never creates or alters tables. Every workflow runs through `orm_db.operation_session`, one transaction per operation, over a pool of TLS-verified connections built by db.py. See [SQLAlchemy migration](sqlalchemy-migration.md).
- User: registration, login and Flask-Login user loading (services/auth_service.py); `cv_text` holds the text read from the uploaded CV (services/profile_service.py).
- UserSkill: skills found in the CV (`ai_extracted`) and skills the user adds (`manual`). A new CV replaces only the `ai_extracted` skills; adding a skill the CV already gave turns that row into `manual`.
- Company: one row per company name per user. Rows are never shared between users or renamed (services/application_service.py).
- JobApplication: add, edit and delete, notes, status and star (services/application_service.py); read by the Tracker (tracker_data.py) and the Dashboard (services/dashboard_service.py). `follow_up_date` stores the star.
- Interview: add, edit and delete, inline notes and the "How did it go?" result (services/interview_service.py). Times are stored in UTC and entered and shown in Europe/Dublin.
- AIAnalysis: match score, missing skills and interview prep results; every run adds a row (services/ai_analysis_service.py).

### Reported hosted verification

The following results were reported by the user and align with [MySQL setup](mysql-setup.md). This documentation update performs no additional testing.

- Migration 001 was applied to the hosted `careerly` database on **3 November 2026**.
- The real hosted Flask `db-check` succeeded against `careerly` with a non-empty session SSL cipher. The user also confirmed that `careerly_app` requires SSL.
- Hosted CAR-158 schema verification on **3 November 2026** passed **136 checks; PASS**. Transaction rollback completed and synthetic test changes were not committed. Coverage included six-table CRUD, required fields, uniqueness, case/accent comparisons, allowed values, defaults, AI score rules, foreign keys and approved deletion behaviour.
- The **empty-database** restore exercise on **3 November 2026** restored all six tables to the separate `careerly_restore_test` database. Exact row counts matched at zero for every table in both databases. Constraint counts matched: 6 PRIMARY KEY, 5 FOREIGN KEY, 2 UNIQUE and 5 CHECK in each database. Populated-data recovery, full schema-definition comparison and restored constraint behaviour were not tested.
- One teammate, `careerly_alina`, verified access using their individual account on 4 November 2026 (04/11/2026): connection succeeded, all six tables were visible, and a non-empty session SSL cipher was separately confirmed. These checks were reported by the user; the other two teammates have not been reported as tested. Interview creation, editing and deletion have user-reported browser persistence evidence; other security/validation/timezone checks use local mocks and remain manually unverified as recorded in [CAR-67 evidence](../interviews/add-interview.md). No separate comprehensive hosted authentication verification is claimed.

### ERD alignment and review scope

- The team has reviewed the six-table ERD and was happy with it. The user subsequently reported agreement on deletion actions, nullability, comparison and timestamp handling for CAR-155. Optional input provenance remains outside that agreement.
- `JobApplication.applied_at` is labelled `date NULL` in the saved diagram. The attribute table now uses nullable `DATE`, correcting the earlier `DATETIME` transcription. The label is readable and has no apparent type ambiguity; it records a date without a time component.
- The diagram specifies `INT` identifiers without explicitly showing `AUTO_INCREMENT`. This document records `INT AUTO_INCREMENT` for all six primary keys as required by CAR-2; foreign keys remain matching signed `INT`.
- Uniqueness, defaults and allowed-value constraints are documented above.
- `AIAnalysis.match_score` is shown as nullable `INT`. The CAR-2 rule refines that to required 0-100 for `cv_match` and NULL otherwise. No additional field is required for these value constraints.
- Optional attributes are explicitly marked `NULL`; the team has confirmed all other attributes are NOT NULL, although the diagram does not spell out every NOT NULL constraint.
- Deletion actions are recorded in section 5 and migration 001.

### Agreed implementation contract

The following decisions were reported by the user as agreed by the team. The application follows them.

- Flask supplies UTC `DATETIME` values without database timestamp defaults. Flask sets `JobApplication.updated_at` whenever an application changes; there is no database automatic update clause.
- Interview scheduling converts local input to UTC for storage and back to local time for display. `DATETIME` itself carries no timezone. `applied_at`, `closing_date` and `follow_up_date` are `DATE` values without timezone conversion.
- Use `utf8mb4_0900_ai_ci` for case/accent-insensitive comparisons and uniqueness. Flask trims skill names before saving, preserves display spelling and avoids duplicates while preserving manually added skills. The combined unique constraint enforces per-user uniqueness; it does not perform trimming.
- Target Aiven MySQL 8.4.11. Migration 001 uses five named CHECK constraints: source, status, analysis type, cv_match score presence/range, and NULL scores for other analysis types. Allowed-value comparisons require exact-case spellings, independently of general collation. Explicit score NULL handling prevents a missing cv_match score passing through SQL UNKNOWN.

### Vocabularies checked in application code

The database does not restrict `work_type`, `opportunity_type`, `interview_type` or `outcome`. The services accept only these values; no database constraints are added for them:

- `work_type`: onsite, hybrid, remote, or NULL.
- `opportunity_type`: internship, graduate job.
- `interview_type`: online, phone, technical, onsite.
- `outcome`: Pending, Passed, Failed. A NULL outcome from older rows is shown as Pending and is not rewritten.

### Future considerations

An optional future enhancement is `AIAnalysis.input_snapshot`, potentially using MySQL `JSON` to retain the CV text, skills and job details used at generation time. It is outside the reviewed six-table attribute definitions and is not a CAR-2 completion requirement. If pursued, the team should separately agree its structure, nullability, defaults, privacy and retention policy, and whether a version or fingerprint is useful.

The current ERD does not retain input snapshots, so the exact inputs cannot be rebuilt. To detect out-of-date results, the AI features store a fingerprint (hash) of the inputs inside `result_text` and compare it with the current CV, skills and job advert. Changed inputs still require a new analysis.

### CAR-2 completion and publication

Teammate review of the six-table ERD has happened, and the team was happy with it. Record that review evidence on CAR-2. The user has subsequently reported agreement on the CAR-155 deletion, nullability, comparison and timestamp decisions recorded above. No reviewer names or approval artefacts are asserted here. Optional future enhancements, including `input_snapshot`, do not block CAR-2 completion.

Local repository history includes the CAR-2 documentation merge. Migration 001 has been applied and hosted schema verification has passed as recorded above. The hosted-mysql implementation was merged through PR #9 on 4 November 2026. Confluence publication remains unverified; record actual publication evidence on CAR-2 according to the team's Definition of Done. One teammate, `careerly_alina`, has verified individual-account access, all six tables visible and a non-empty session SSL cipher on 4 November 2026. Connection verification for the other two teammates remains pending. Populated-data recovery remains outstanding. Interview writes have the user-reported evidence linked above; this does not establish every authentication/security/failure scenario. See [MySQL setup](mysql-setup.md) for setup instructions, verification limits and the migration application record.
