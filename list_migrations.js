const fs = require('fs');
const migrationsDir = 'D:\\personal-rag-assistant\\backend\\alembic\\versions';
const files = fs.readdirSync(migrationsDir).filter(f => f.startsWith('000') && f.endsWith('.py'));
files.sort();
files.forEach(f => console.log(f));
console.log('Total:', files.length);