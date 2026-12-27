#!/usr/bin/env node
// Starts Softfall's own command, softfall/cli.py, with a Python it works with.
'use strict';

const {spawnSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const cli = path.join(__dirname, '..', 'softfall', 'cli.py');
const mac = process.platform === 'darwin';
const uvStart = ['uv', 'run', '--quiet', '--no-project', '--python', '3.12'];

const skipVoice = new Set(['setup', 'uninstall']);

function voicePython(home = os.homedir()) {
    const voice = path.join(home, '.local', 'share', 'softfall', 'voice', 'bin', 'python');
    try {
        fs.accessSync(voice, fs.constants.X_OK);
        if (fs.statSync(voice).isFile()) {
            const probe = spawnSync(voice, ['-c', 'import encodings, pathlib'], {stdio: 'ignore', timeout: 5000});
            if (!probe.error && probe.status === 0) {
                return voice;
            }
        }
    } catch {}
    return null;
}

const cliArgs = process.argv.slice(2);
const useVoice = mac && !skipVoice.has(cliArgs[0]);
const voice = useVoice ? voicePython() : null;
const start = mac ? (voice ? [voice] : uvStart) : ['/usr/bin/python3'];
let run = spawnSync(start[0], [...start.slice(1), cli, ...cliArgs], {stdio: 'inherit'});
if (run.error && mac && voice) {
    run = spawnSync(uvStart[0], [...uvStart.slice(1), cli, ...cliArgs], {stdio: 'inherit'});
}
if (run.error) {
    console.error(mac ? 'Softfall needs uv on a Mac: https://docs.astral.sh/uv' : 'Softfall needs Python 3.11 or later at /usr/bin/python3.');
    process.exit(1);
}
process.exit(run.status ?? 1);
