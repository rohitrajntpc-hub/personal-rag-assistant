import { useState, type FormEvent } from 'react';
import { api } from '@/api/client';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Select } from '@/components/ui/select';
import { Textarea } from '@/components/ui/textarea';

interface ResumeResult {
  resume_content: string;
  ats_estimate: number | null;
  gaps: string[];
  suggestions: string[];
}

const lines = (value: string) => value.split('\n').map((line) => line.trim()).filter(Boolean);
const skills = (value: string) => value.split(/[,\n]/).map((skill) => skill.trim()).filter(Boolean);

export function ResumeBuilderPage() {
  const [result, setResult] = useState<ResumeResult | null>(null);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [experience, setExperience] = useState<number[]>([0]);
  const [education, setEducation] = useState<number[]>([]);
  const [nextId, setNextId] = useState(1);

  async function build(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const get = (key: string) => String(data.get(key) ?? '').trim();
    setPending(true);
    setError('');
    setResult(null);
    try {
      setResult(await api<ResumeResult>('/api/resume/builder', {
        method: 'POST',
        body: JSON.stringify({
          personal_info: { name: get('name'), contact: get('contact'), summary: get('summary') },
          experience: experience.map((id) => ({
            title: get(`title-${id}`), company: get(`company-${id}`),
            dates: get(`dates-${id}`), bullets: lines(get(`bullets-${id}`)),
          })),
          education: education.map((id) => ({
            degree: get(`degree-${id}`), institution: get(`institution-${id}`),
            graduation: get(`graduation-${id}`),
          })),
          skills: [...new Set([...skills(get('technical')), ...skills(get('soft'))])],
          template: get('template'),
          job_description: get('job'),
        }),
      }));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not generate the resume.');
    } finally {
      setPending(false);
    }
  }

  function download(html: string) {
    const url = URL.createObjectURL(new Blob([html], { type: 'text/html;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'resume.html';
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6">
      <h1 className="text-2xl font-semibold">Resume Builder</h1>
      <div className="grid items-start gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader><CardTitle>Resume details</CardTitle></CardHeader>
          <CardContent>
            <form className="space-y-4" onSubmit={build} onReset={() => {
              setExperience([0]);
              setEducation([]);
              setResult(null);
              setError('');
            }}>
              <fieldset disabled={pending} className="space-y-4">
                <label className="block text-sm">Full name<Input name="name" required minLength={2} /></label>
                <label className="block text-sm">Contact<Input name="contact" /></label>
                <label className="block text-sm">Professional summary<Textarea name="summary" /></label>
                {experience.map((id, index) => (
                  <fieldset key={id} className="space-y-2 rounded-md border border-border p-3">
                    <legend className="px-1 text-sm font-medium">Experience {index + 1}</legend>
                    <label className="block text-sm">Job title<Input name={`title-${id}`} required /></label>
                    <label className="block text-sm">Company<Input name={`company-${id}`} required /></label>
                    <label className="block text-sm">Dates<Input name={`dates-${id}`} /></label>
                    <label className="block text-sm">
                      Achievements, one per line<Textarea name={`bullets-${id}`} />
                    </label>
                    <Button type="button" variant="ghost" size="sm" onClick={() =>
                      setExperience((items) => items.filter((item) => item !== id))
                    }>Remove experience</Button>
                  </fieldset>
                ))}
                <Button type="button" variant="secondary" onClick={() => {
                  setExperience([...experience, nextId]);
                  setNextId(nextId + 1);
                }}>Add experience</Button>
                {education.map((id, index) => (
                  <fieldset key={id} className="space-y-2 rounded-md border border-border p-3">
                    <legend className="px-1 text-sm font-medium">Education {index + 1}</legend>
                    <label className="block text-sm">Degree<Input name={`degree-${id}`} required /></label>
                    <label className="block text-sm">Institution<Input name={`institution-${id}`} required /></label>
                    <label className="block text-sm">Graduation<Input name={`graduation-${id}`} /></label>
                    <Button type="button" variant="ghost" size="sm" onClick={() =>
                      setEducation((items) => items.filter((item) => item !== id))
                    }>Remove education</Button>
                  </fieldset>
                ))}
                <Button type="button" variant="secondary" onClick={() => {
                  setEducation([...education, nextId]);
                  setNextId(nextId + 1);
                }}>Add education</Button>
                <label className="block text-sm">Technical skills, comma separated<Input name="technical" /></label>
                <label className="block text-sm">Soft skills, comma separated<Input name="soft" /></label>
                <label className="block text-sm">Template
                  <Select name="template" defaultValue="standard">
                    <option value="standard">Standard</option>
                    <option value="modern">Modern</option>
                    <option value="minimal">Minimal</option>
                    <option value="executive">Executive</option>
                  </Select>
                </label>
                <label className="block text-sm">Job description (optional)<Textarea name="job" /></label>
                {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
                <div className="flex flex-wrap gap-2">
                  <Button type="submit">{pending ? 'Generating…' : 'Generate resume'}</Button>
                  <Button type="reset" variant="ghost">Reset</Button>
                </div>
              </fieldset>
            </form>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Resume preview</CardTitle></CardHeader>
          <CardContent className="space-y-4">
            {result ? (
              <>
                <iframe title="Generated resume" sandbox="" srcDoc={result.resume_content} className="h-[34rem] w-full rounded-md border" />
                <Button onClick={() => download(result.resume_content)}>Download HTML</Button>
                {result.ats_estimate !== null && <p className="text-sm">Job keyword coverage estimate {result.ats_estimate}%</p>}
                {result.gaps.length > 0 && <p className="text-sm">Unmatched job terms: {result.gaps.join(', ')}</p>}
                <ul className="list-disc space-y-1 pl-5 text-sm">{result.suggestions.map((item) =>
                  <li key={item}>{item}</li>
                )}</ul>
              </>
            ) : <p className="text-sm text-muted-foreground">Generate a resume to see the preview.</p>}
          </CardContent>
        </Card>
      </div>
    </main>
  );
}
