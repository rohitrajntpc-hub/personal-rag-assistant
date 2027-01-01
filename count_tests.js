const { exec } = require('child_process');
exec('cd D:\\personal-rag-assistant\\backend && C:\\Users\\rohit\\AppData\\Local\\Python\\bin\\python.exe -m pytest app/tests --collect-only -q', (error, stdout, stderr) => {
  const lines = stdout.split('\n').filter(l => l.startsWith('app/tests/'));
  console.log('Collected ' + lines.length + ' tests');
  if (error) console.error('Error:', error.message);
  if (stderr) console.error('Stderr:', stderr.substring(0, 200));
  process.exit(0);
});