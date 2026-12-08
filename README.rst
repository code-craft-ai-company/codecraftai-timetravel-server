==================================
Code Craft AI TimeTravel Server
==================================

The ``codecraftai-timetravel-server`` package is a web service that provides a web interface for the ``codecraftai-timetravel-pod`` package. It is built on the ``codecraftai-webservice-flask`` stack and offers trace reception, persistence, remote debug control, and a web UI for time-travel debugging of instrumented applications.

Highlights
==========

- Persistence and data foundation: ORM models, credential store, server configuration model, and pluggable trace-data storage backends.
- Process lifecycle: service registration, unregistration, heartbeat reception, and a persistent process registry.
- Remote debug control: portal discovery, activation/deactivation, trace-configuration management, and debug-session coordination.
- Trace data reception: TCP and Unix-socket stream receivers, hybrid-format deserializer, back-pressure, and stream multiplexing.
- REST API and web UI: process management, portal control, trace configuration, debug sessions, and timeline/call-graph/variable views.
- Authentication, authorization, TLS, audit logging, and operational concerns (migrations, metrics, retention, graceful shutdown).

Repository Structure
====================

- ``development/`` - Runtime environment scripts.
- ``repository-setup/`` - Repository homing and setup scripts.
- ``source/packages/`` - Package source code.
- ``source/site/`` - Flask site and web UI assets.
- ``source/testroots/`` - TestBase test roots.
- ``specs/`` - Requirements and design documentation organised by feature layer.

Environment Setup
=================

When working in a Codex container:

.. code-block:: bash

   ./development/setup-agent-container

For local development:

.. code-block:: bash

   ./repository-setup/rehome-repository
   ./development/setup-envrionment

Running Tests
=============

Activate the virtual environment:

.. code-block:: bash

   source .venv/bin/activate

Run the single-host test suite:

.. code-block:: bash

   testbase testing run --root source/testroots/ccai --includes=ccai.tests.singlehost.timetravelserver --output=./.output

Security Settings
=================

The server is secure by default; each relaxation is an explicit opt-out.

``TIMETRAVEL_CONTROL_CREDENTIAL_KEY`` (environment, required)
   The server secret that encrypts the per-process remote control credentials stored in the
   database (Fernet, an authenticated cipher).  One or more Fernet keys separated by commas;
   the first key encrypts and every key decrypts, so to rotate the key, put the new key first,
   restart (the stored credentials are re-encrypted with the new key), then drop the old key.
   Make a key with:

   .. code-block:: bash

      python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

   Without the key the server refuses to start with a ``ConfigurationError``, unless
   ``allow_plaintext_control_credentials`` is set.  When upgrading from 1.4.x, the plaintext
   credentials already stored are encrypted at the first startup with the key; the database
   migration itself needs no key.

``allow_plaintext_control_credentials`` (server setting, default ``false``)
   Store the control credentials in plaintext when no key is configured.  Read at startup; the
   environment variable ``TIMETRAVEL_ALLOW_PLAINTEXT_CONTROL_CREDENTIALS=true`` overrides it (so
   a server can be started this way before any setting is stored).

``allow_remote_control_address_mismatch`` (server setting, default ``false``)
   A pod's ``remote_control_address`` must name the IP address its registration came from (a pod
   on the server's host may register any loopback address).  Host names are not resolved, so a
   pod on another host must register its IP address.  Set this for pods the server sees through
   NAT or a proxy.

``allow_insecure_remote_listen`` (server setting, default ``false``)
   Allow the API and stream receiver to listen on a non-loopback address without TLS.

Process ownership
   A registered process belongs to the pod credential that registered it.  Another credential
   that re-registers the same host and pid, or heartbeats or unregisters the process, is
   refused with ``403 Forbidden``.  Processes registered before 1.5.0 have no owner: the first
   credential that registers, heartbeats or unregisters one claims it.  Rotating a credential
   hands its processes to the new credential.  A record whose credential was revoked can be
   removed by an administrator (force-disconnect, then delete, through the process API) so that
   a pod with another credential can register the same host and pid.

Standards and Conventions
=========================

- Feature specifications under ``specs/`` are organised by layer (``s0-*`` persistence, ``s1-*`` process lifecycle, ``s2-*`` remote control, and so on).

Additional Resources
====================

- Feature specification folders under ``specs/`` define each server subsystem in detail.
