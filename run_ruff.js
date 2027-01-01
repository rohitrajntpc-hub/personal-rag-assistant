const { exec } = require('child_process');
exec('cd D:\\personal-rag-assistant\\backend && C:\\Users\\rohit\\AppData\\Local\\Python\\python311\\python.exe -m ruff check app', (error, stdout, stderr) => {
  console.log('STDOUT:', stdout);
  console.log('STDERR:', stderr);
  if (error) console.log('Error:', error.message);
  process.exit(0);
});