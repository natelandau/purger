## v0.7.0 (2026-12-31)

### Feat

- **output**: color sizes, risk tiers, and failed tools (#28)

## v0.6.0 (2026-12-28)

### Feat

- **clean**: choose what to clean on one screen (#27)
- **plugins**: clean desktop app and browser caches (#25)
- **plugins**: clean Clang modules and Maestro temp folders (#24)
- **claude-code**: clean temp folders of idle sessions (#23)
- **simulators**: offer to reset simulator devices (#22)
- **clean**: check a tool's cache folder before cleaning (#19)
- **cli**: color cache sizes by how large they are (#18)

### Fix

- **plugins**: keep the Yarn 2+ package cache (#21)
- **cli**: mark Partial purge when known sizes fall short (#20)

## v0.5.0 (2026-11-12)

### Feat

- **cli**: show measuring rows only for plugins that can run (#15)

## v0.4.1 (2026-11-12)

### Fix

- **cli**: ask clean confirmations with rich prompts (#14)

## v0.4.0 (2026-11-12)

### Feat

- **cli**: show what each cache holds with -v (#12)
- **plugins**: add a Ruby plugin for old gem versions

### Refactor

- **plugins**: describe plugins with plainly named fields (#13)

## v0.3.0 (2026-11-11)

### Feat

- **plugins**: add a projects plugin and a config file (#11)
- **plugins**: remove the Ansible plugin
- **plugins**: skip a plugin while its tool is running (#10)
- **plugins**: add a Poetry cache and virtualenvs plugin (#9)

## v0.2.0 (2026-11-10)

### Feat

- **plugins**: add JavaScript and Apple developer tool plugins
- **cli**: sort the cache table by name
- **cli**: drop the skipped-plugin list below the cache table
- **cli**: use a minimal style for the cache tables
- **cli**: list each plugin on one line in help
- **plugins**: add ten cache plugins (#7)
- **cli**: show one row per tool and a before and after clean table (#5)
- **plugins**: add eight cache plugins and brew autoremove (#4)
- add the purger cli for finding and cleaning tool caches (#3)

### Fix

- **plugins**: count brew formula folders in the footprint (#8)
- **plugins**: find old Playwright builds when measured, not at import
- **plugins**: skip docker and podman when the engine is remote
- **plugins**: correct cache detection and the brew size total
- **clean**: clarify failure messages and correct partial-purge marks (#6)
