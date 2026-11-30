---
status: accepted
---
# Linux, macOS and Windows from day one

The collector must run on a Linux machine, a macOS machine and a Windows PC from the first release, not as a later port. Path handling, home-directory discovery, file locking and line endings are designed for all three from the start, and tests cover all three path conventions with synthetic fixtures.
