const { exec } = require('child_process');
exec('where python', (error, stdout, stderr) => {
  if (error) { console.error('error:', error.message); return; }
  if (stderr) { console.error('stderr:', stderr); return; }
  console.log('python location:', stdout.trim());
});