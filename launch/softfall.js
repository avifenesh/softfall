#!/usr/bin/env node
// Starts Softfall's own command, softfall/cli.py, with a Python it works with.
'use strict';

const {spawnSync} = require('node:child_process');
const path = require('node:path');

const cli = path.join(__dirname, '..', 'softfall', 'cli.py');
const mac = process.platform === 'darwin';
const start = mac ? ['uv', 'run', '--quiet', '--no-project', '--python', '3.12'] : ['/usr/bin/python3'];
const run = spawnSync(start[0], [...start.slice(1), cli, ...process.argv.slice(2)], {stdio: 'inherit'});
if (run.error) {
    console.error(mac ? 'Softfall needs uv on a Mac: https://docs.astral.sh/uv' : 'Softfall needs Python 3.11 or later at /usr/bin/python3.');
    process.exit(1);
}
process.exit(run.status ?? 1);
