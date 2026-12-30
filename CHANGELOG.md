# Changelog

## [1.2.13] - 2026-12-30

### Added

- notes import history

### Changed

- skip exact duplicates during notes import
- improve import of different encodings

### Fixed

- missing meta data during notes import

## [1.2.12] - 2026-12-27

### Added

- email reminders for planner items

## [1.2.11] - 2026-12-22

### Added

- support for note_links in planner items
- EMAIL_FROM_NAME and EMAIL_REPLY_TO settings

### Changed

- planner digests now show yesterday tasks, statuses and linked note titles
- updated glibc in the Docker image

### Fixed

- isolated browser sessions by Web origin

## [1.2.10] - 2026-12-07

### Added

- daily planner digest emails
- user preferences API with timezone and planner digest settings
- SMTP email transport and notification templates
- Celery worker, Beat and Redis setup

### Changed

- moved week_start_day and merge_weekends from user to preferences
- updated dependencies

## [1.2.9] - 2026-11-30

### Added

- scan_images script that checks vulnerabilities

### Fixed

- set stable libs versions
- attachments upload limit
- preserve application logging when running migrations

## [1.2.8] - 2026-11-22

### Added

- constraint.txt for transitive libs

### Fixed

- build nginx with stable zlib version
- versions in dockerfile
- limit auth requests in nginx config

## [1.2.7] - 2026-11-19

### Added

- AuthSession model and AuthSessionHelper
- BrowserSessionHelper
- notes append api method

### Changed

- JWT auth
- google auth
- github workflows

### Fixed

- checking of notes folders owner

## [1.2.6] - 2026-11-14

### Added

- notes images preview
- notes file attachments

### Fixed

- notes import bug

## [1.2.5] - 2026-11-11

### Added

- notes attachments

## [1.2.4] - 2026-11-06

### Changed

- improved notes search

## [1.2.3] - 2026-10-23

### Added

- Note.is_pinned column

## [1.2.2] - 2026-10-19

### Changed

- updated dependencies
- updated README

### Fixed

- monthly agendas creation

## [1.2.1] - 2026-09-12

### Added

- db indexes for PlannerDayItem and PlannerAgendaItem models

### Changed

- use env vars for sqlalchemy config params

### Fixed

- optimized db queries number
- removed sqlite related code

## [1.2.0] - 2026-07-26

### Added

- Note.search_vector field for full-text search
- Notes search schemas, services and API

### Changed

- Use postgres for tests instead of sqlite

## [1.1.10] - 2026-07-14

### Changed

- Make User.hashed_password nullable
- Allow null values for current_password in the change_password view
- Set google auth user password to None on creation

## [1.1.9] - 2026-05-19

### Changed

- Prevent inactive users from signing in

## [1.1.8] - 2026-05-15

### Added

- IS_SIGNUP_DISABLED env var

## [1.1.7] - 2026-05-10

### Fixed

- Notes export and import bugs

## [1.1.6] - 2026-05-02

### Added

- Google OAuth2 support

## [1.1.5] - 2026-04-15

### Fixed

- Fixed planner agenda items counts

## [1.1.4] - 2026-04-14

### Added

- Screenshots for README

### Changed

- Updated README

## [1.1.3] - 2026-04-12

### Added

- Added User.merge_weekends field
- Added get_items_by_range planner API method

### Changed

- Increased planner item text length
- Added sanitization for note body HTML
- Updated requirements
- Updated auth requirements and code
- Updated tests

## [1.1.2] - 2026-03-24

### Added

- Ability to import Markdown, HTML and TXT notes

## [1.1.1] - 2026-03-15

### Added

- Ability to export notes as Markdown, HTML and PDF

## [1.1.0] - 2026-03-07

### Added

- Models, schemas, services and API for Notes

### Changed

- Refactored existing schemas
- Updated tests

## [1.0.2] - 2026-01-11

### Fixed

- Restored accidentaly removed initial migration

## [1.0.1] - 2025-12-16

### Fixed

- Fixed sign-in to accept email as username

## [1.0.0] - 2025-12-01

### Added

- Models, schemas, services and API for:
  - daily planner
  - monthly and custom agendas
- User authentication with JWT
