---
pretty_name: Medical Psychology
language:  
- en
license: apache-2.0
tags:
- medical
- psychology
- clinical
- healthcare
- mental-health
- diagnosis
- therapy
- synthetic
- chain-of-thought
- clinical-reasoning
- psychiatry
- medicine
task_categories:
- text-generation
- question-answering

size_categories:
- 100K<n<1M
paperswithcode_id: null
dataset_info:
  features:
    - name: prompt
      dtype: string
    - name: complex_cot
      dtype: string
    - name: response
      dtype: string
  splits:
    - name: train
      num_examples: 296499
---

# Medical Psychology Dataset

The Medical Psychology Dataset is a specialised, comprehensive resource (~260M tokens, 296k examples) generated using advanced distillation techniques. It provides structured clinical and psychological reasoning traces with a strong emphasis on diagnostic processes, therapeutic approaches, and evidence-based healthcare knowledge. Covering 15+ medical specialities, 10+ psychology branches, and multiple mental health conditions, the dataset serves as a substantial domain-specific corpus for training and evaluating reasoning-capable AI systems in healthcare, psychological analysis, and medical research.

## Summary

• **Domain**: Medical, Psychology, Clinical Healthcare, Mental Health  
• **Scale**: ~296,500 examples of specialised medical and psychological content 
• **Goal**: Train and evaluate reasoning-capable LLMs for medical and psychological applications  
• **Source**: Generated using advanced distillation techniques with healthcare reasoning focus 
• **Languages**: English (clinical/medical focus)  
• **License**: Apache 2.0  

## Loading & Usage

```python
from datasets import load_dataset

dataset = load_dataset("169Pi/medical_psychology")

print(dataset["train"][0])
```

## Data Preview

| prompt | complex_cot | response |
|--------|-------------|----------|
| A 45-year-old patient presents with persistent sadness, loss of interest in activities, and sleep disturbances for 6 weeks. What are the key diagnostic considerations and initial treatment approach? | Let me analyze this case systematically. The patient presents with a triad of symptoms: persistent sadness, anhedonia (loss of interest), and sleep disturbances lasting 6 weeks. This duration and symptom constellation suggests Major Depressive Disorder... | Based on the clinical presentation, the primary diagnostic consideration is Major Depressive Episode. The treatment approach should include comprehensive assessment, psychotherapy (CBT or IPT), and consideration of antidepressant medication if indicated. |
| Explain the neurobiological mechanisms underlying panic disorder and discuss evidence-based treatment approaches. | Panic disorder involves complex neurobiological mechanisms primarily centered in the fear circuitry. The amygdala, as the brain's alarm system, becomes hyperactive and triggers the fight-or-flight response inappropriately... | Panic disorder results from dysregulation in brain fear circuits, particularly involving the amygdala, locus coeruleus, and prefrontal cortex. Evidence-based treatments include CBT with exposure therapy and SSRIs as first-line medications. |

## Dataset Structure

| Field | Type | Description |
|-------|------|-------------|
| prompt | string | Medical/psychological question, case study, or clinical scenario |
| complex_cot | string | Detailed clinical reasoning and diagnostic process |
| response | string | Evidence-based answer with clinical recommendations |

## Splits & Statistics

• **Train**: ~296,500 examples  


## Medical Domain Coverage

### 1. Clinical Medicine
- **Internal Medicine** - General medical conditions and systemic diseases
- **Emergency Medicine** - Acute care and critical decision-making
- **Family Medicine** - Primary care and preventive medicine
- **Paediatrics** - Child health and developmental medicine
- **Geriatrics** - Elderly care and age-related conditions

### 2. Medical Specialties
- **Cardiology** - Heart and cardiovascular system disorders
- **Neurology** - Nervous system and neurological conditions
- **Psychiatry** - Mental health and psychiatric disorders
- **Oncology** - Cancer diagnosis, treatment, and care
- **Endocrinology** - Hormonal and metabolic disorders
- **Gastroenterology** - Digestive system disorders
- **Pulmonology** - Respiratory system conditions
- **Nephrology** - Kidney and urinary system disorders

### 3. Diagnostic & Treatment Areas
- **Radiology** - Medical imaging and interpretation
- **Pathology** - Disease diagnosis through laboratory analysis
- **Pharmacology** - Drug therapy and medication management
- **Surgery** - Surgical procedures and perioperative care
- **Anesthesiology** - Pain management and anaesthetic procedures

## Psychology Domain Coverage

### 1. Core Psychology Branches
- **Clinical Psychology** - Mental health assessment and treatment
- **Cognitive Psychology** - Mental processes and information processing
- **Social Psychology** - Social behavior and group dynamics
- **Developmental Psychology** - Human development across lifespan
- **Abnormal Psychology** - Psychological disorders and psychopathology

### 2. Applied Psychology Areas
- **Health Psychology** - Psychological factors in health and illness
- **Neuropsychology** - Brain-behavior relationships
- **Forensic Psychology** - Psychology in legal contexts
- **Educational Psychology** - Learning and educational processes
- **Industrial Psychology** - Workplace behavior and organizational psychology

### 3. Therapeutic & Assessment Methods
- **Psychotherapy Modalities** - CBT, DBT, Psychodynamic, Humanistic approaches
- **Psychological Testing** - Intelligence, personality, and clinical assessments
- **Behavioral Interventions** - Applied behavior analysis and modification
- **Group Therapy** - Group dynamics and therapeutic processes
- **Crisis Intervention** - Emergency psychological support

## Mental Health Conditions Covered

### 1. Mood Disorders
- Major Depressive Disorder, Bipolar Disorder, Persistent Depressive Disorder
- Seasonal Affective Disorder, Postpartum Depression

### 2. Anxiety Disorders
- Generalised Anxiety Disorder, Panic Disorder, Social Anxiety Disorder
- Specific Phobias, Agoraphobia, Separation Anxiety

### 3. Trauma & Stress-Related Disorders
- Post-Traumatic Stress Disorder (PTSD), Acute Stress Disorder
- Adjustment Disorders, Complex PTSD

### 4. Neurodevelopmental & Cognitive Disorders
- Autism Spectrum Disorders, ADHD, Learning Disabilities
- Dementia, Mild Cognitive Impairment, Delirium

### 5. Personality & Behavioural Disorders
- Borderline, Narcissistic, Antisocial Personality Disorders
- Eating Disorders, Substance Use Disorders, Impulse Control Disorders

## Use Cases

• **Clinical Decision Support** → Training AI models for medical diagnosis and clinical decision support  
• **Psychological Assessment** → Developing psychological assessment and therapeutic recommendation systems  
• **Medical Education** → Building medical education and training platforms  
• **Mental Health Tools** → Creating mental health screening and intervention tools  
• **Medical Research** → Supporting medical research and evidence synthesis  
• **Clinical Documentation** → Enhancing clinical documentation and case analysis  
• **Patient Education** → Developing patient education and health information systems  
• **Telehealth Platforms** → Building telehealth and remote consultation platforms  
• **Healthcare Analytics** → Population health research and outcome analysis  
• **Clinical Guidelines** → Evidence-based practice recommendations and protocol development  

## Dataset Creation Process

1. **Advanced Distillation** → Sophisticated generation process using distillation techniques
2. **Clinical Reasoning Focus** → Realistic medical cases with detailed diagnostic reasoning
3. **Evidence-Based Content** → Treatment recommendations aligned with current medical standards
4. **Comprehensive Analysis** → Detailed psychological analyses and clinical assessments
5. **Quality Assurance** → Structured for research-grade medical and psychological applications

## Key Features

• **Medical-Psychology Focus** → Specialized healthcare reasoning across 15+ medical specialties and 10+ psychology branches  
• **Clinical Reasoning** → Includes diagnostic processes, treatment planning, and case analysis  
• **Comprehensive Coverage** → Clinical medicine, medical specialities, psychology branches, and mental health conditions  
• **Research-Grade Quality** → Structured for medical research and psychological studies  
• **Chain-of-Thought Reasoning** → Detailed clinical reasoning traces in complex_cot field  
• **Evidence-Based Practice** → Aligned with current medical and psychological standards  

## Content Types

• **Case Studies** → Real-world clinical scenarios and patient presentations  
• **Diagnostic Scenarios** → Complex diagnostic reasoning and differential diagnosis  
• **Treatment Protocols** → Evidence-based treatment recommendations and therapeutic approaches  
• **Research Questions** → Medical and psychological research methodologies and analysis  
• **Clinical Guidelines** → Best practices and standard-of-care protocols  
• **Assessment Tools** → Psychological testing and clinical evaluation methods  

## License

This dataset is released under the **Apache 2.0 License**, allowing free use, modification, and distribution for research and commercial purposes.

## Limitations & Ethical Considerations

• **Synthetic Data**: All cases are synthetic and do not contain real patient information - ensures privacy protection  
• **Clinical Accuracy**: Content is generated for educational and research purposes - not for direct clinical use  
• **Professional Judgment**: Should complement, not replace, clinical expertise and professional medical judgment  
• **Evidence-Based Practice**: Aligned with current medical and psychological standards at the time of generation  
• **Educational Use**: Designed for training, research, and educational applications in healthcare AI  
• **Not Medical Advice**: This dataset is for AI training and research - not for providing medical advice to patients  
• **Quality Assurance**: While extensively validated, healthcare applications require additional clinical oversight 

“Dataset reflects medical standards at time of generation (2025). Users should verify with the latest clinical guidelines.” 

## Research Applications

• **Medical Research** → Clinical trial design, systematic reviews, meta-analyses  
• **Psychological Studies** → Behavioural research, cognitive assessments, intervention studies  
• **Healthcare Analytics** → Population health, outcome research, quality improvement  
• **Clinical Guidelines** → Evidence-based practice recommendations, protocol development  
• **Medical Education** → Case-based learning, clinical reasoning training, assessment tools  
• **Public Health** → Disease prevention, health promotion, epidemiological studies  
• **AI Healthcare** → Building intelligent clinical decision support systems  
• **Mental Health Research** → Understanding psychological disorders and treatment outcomes  

## Citation

```bibtex
@misc{169pi2025medical-psychology,
  title = {Medical Psychology},
  author = {169Pi AI Team},
  year = {2025},
  howpublished = {\url{https://huggingface.co/datasets/169Pi/medical_psychology}},
}
```

## About 169Pi

We are an emerging company building the AI ecosystem, like the Alpie-core suite of models, datasets and more. Our mission is to advance open-source AI research by releasing large-scale, high-quality reasoning datasets across multiple domains (healthcare, education, benchmarking, and more). The Medical Psychology Dataset represents our commitment to advancing AI capabilities in healthcare and mental health applications while maintaining the highest ethical standards.

## Community & Contributions

• **Issues & Discussions**: Open issues or start discussions on the HuggingFace dataset page  
• **Contributions**: Pull requests welcome for error reporting, quality improvements, and dataset extensions  
• **Healthcare Applications**: Share your model results and healthcare use cases with the community  
• **Research Collaboration**: Connect with researchers working on medical AI and mental health technology  
• **Clinical Validation**: Collaborate on validating AI applications in healthcare settings  

We welcome contributions from clinicians, psychologists, researchers, and developers. Share fine-tuning results, propose domain expansions, or collaborate on validation studies. Join the discussions to engage.

## Why this matters

This dataset represents one of the largest open-source resources for medical and psychological reasoning. By releasing it under Apache 2.0, we aim to accelerate responsible innovation in AI-driven healthcare and mental health technologies.

---

The Medical Psychology Dataset is one of the largest open-source resources for clinical and psychological reasoning, representing a significant contribution to medical AI research, psychological assessment, and healthcare technology. Released under Apache 2.0, it aims to accelerate responsible innovation in AI-driven healthcare and mental health.