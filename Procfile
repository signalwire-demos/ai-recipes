# One web process. serve.py binds $PORT, which the platform sets.
# No root Dockerfile on purpose: Dokku picks the Dockerfile builder whenever one
# sits at the repo root, and that would shadow the buildpack for the whole repo.
# The per-recipe Dockerfiles live in recipes/*/ and are untouched by this.
web: python serve.py
