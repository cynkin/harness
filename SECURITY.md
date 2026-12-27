# Security

## Reporting a problem

Please report a security problem privately, not in an issue or a pull request:

1. Open <https://github.com/cynkin/harness/security/advisories/new>, or the repository's **Security**
   tab and **Report a vulnerability**. You need a GitHub account.
2. Say which version you have (Settings > About), what an attacker could do, and the steps that show it.
   A small example page or file helps. Leave out real keys, passwords and other people's data.

Only the maintainers see the report. We will answer there, tell you when a fix is out, and name you in
the advisory if you want that. cuse is a small project, without a bounty and without a promised time to
answer. Please give us time to release a fix before you publish.

## Versions

Only the newest version gets fixes. The app tells you when there is one.

## What counts

Reports we want most:

- a web page, file, e-mail or MCP server that makes cuse do something the person did not ask for,
  without the question that should come first;
- a way round the permission rules, the refusals that hold in every mode, or the shell sandbox;
- an API key, password or token that reaches a model, a log, a website or another program;
- another program or website that can use cuse's local server, the phone connection or the relay;
- an update that installs without a valid signature.

Usually not a security problem:

- the model making a mistake within what you allowed. Please open an ordinary issue;
- what happens after you turn on free mode or YOLO, or answer "always allow". A refusal that should hold
  in every mode and does not is one, though;
- a program that already runs as you with full rights on the PC;
- the warning Windows shows for the installer: cuse is not signed with a certificate yet.

The design of the safety rules is in [docs/developing.md](docs/developing.md) and
[docs/designs/harness.md](docs/designs/harness.md).
