import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Workbook, SpreadsheetFile } from '@oai/artifact-tool';

const out = path.dirname(fileURLToPath(import.meta.url));
const manifest = JSON.parse(await fs.readFile(path.join(out, 'review-manifest.json'), 'utf8'));
const wb = Workbook.create();
const review = wb.worksheets.add('Review');
const audit = wb.worksheets.add('Page audit');
const guide = wb.worksheets.add('Guide');
const fields = [
  ['review_id','Review ID'],['page','Page'],['product','Product from parser'],['primary_url','Open leaflet'],
  ['suggested_total_sek','Suggested total SEK'],['suggested_quantity','Suggested qty'],['suggested_unit','Suggested unit'],
  ['review_status','Review status'],['correct_total_sek','Correct total SEK'],['correct_quantity','Correct qty'],
  ['correct_unit','Correct unit'],['correct_product','Correct product name'],['membership','WillysPlus required'],
  ['valid_from','Valid from'],['valid_to','Valid to'],['deposit_total_sek','Extra deposit total SEK'],
  ['purchase_limit','Purchase limit'],['extra_tiers','Additional qty:SEK tiers'],['issue','Issue type'],
  ['printed_price','Printed price text'],['notes','Your notes'],['leaflet_title','Leaflet edition'],['stores','Stores'],['all_urls','All store leaflet URLs']
];
function col(n) { let s=''; for(n++;n;n=Math.floor((n-1)/26)) s=String.fromCharCode(65+(n-1)%26)+s; return s; }
function base(sheet, range, title) {
  sheet.showGridLines = false;
  sheet.getRange(range).format.font.name = 'Arial';
  sheet.getRange(range).format.font.size = 10;
  sheet.getRange(range).format.font.color = '#253C33';
  sheet.getRange(range).format.verticalAlignment = 'center';
  sheet.getRange('A2').values = [[title]];
  sheet.getRange('A2').format.font.size = 15;
  sheet.getRange('A2').format.font.bold = true;
  sheet.getRange('A2:D2').format.borders = {bottom:{style:'thin',color:'#B8C7B3'}};
  sheet.getRange('A2:D2').format.rowHeight = 28;
}
function header(sheet, range) {
  const r=sheet.getRange(range);
  r.format.fill='#294F3F'; r.format.font.color='#FFFFFF'; r.format.font.bold=true;
  r.format.horizontalAlignment='center'; r.format.wrapText=true; r.format.rowHeight=43;
  r.format.borders={insideVertical:{style:'thin',color:'#FFFFFF'}};
}
function hyperlink(sheet, cell, url, label='Open leaflet') {
  sheet.getRange(cell).formulas=[[`=HYPERLINK("${url.replaceAll('"','""')}","${label}")`]];
  sheet.getRange(cell).format.font.color='#286B8A';
}

const last=7+manifest.records.length;
base(review, `A1:Y${last}`, 'Willys price verification');
review.tabColor='#294F3F';
review.getRange('A3').values=[['Yellow cells are your inputs. Review all prices, including suggestions. Keep source IDs unchanged.']];
review.getRange('A4').values=[['Product entries']];
review.getRange('B4').formulas=[[`=COUNTA(C8:C${last})`]];
review.getRange('D4').values=[['Price inputs OK']];
review.getRange('E4').formulas=[[`=COUNTIFS(Y8:Y${last},"Price fields complete")`]];
review.getRange('G4').values=[['Missing suggestions']];
review.getRange('I4').values=[[manifest.records.filter(r=>!r.source.price).length]];
review.getRange('A5').values=[['Missing suggestions first. Use Page audit for omitted products. Detailed field instructions are on Guide.']];
review.getRange('A7:X7').values=[fields.map(([,label])=>label)];
review.getRange('Y7').values=[['Primary input check']];
review.getRange(`A8:X${last}`).values=manifest.records.map(r=>fields.map(([key])=>r.row[key] === '' ? null : r.row[key]));
const widths=[17,7,43,16,15,11,12,17,15,11,12,43,17,15,15,19,29,29,24,30,60,39,55,80];
widths.forEach((width,i)=>{review.getRange(`${col(i)}7:${col(i)}${last}`).format.columnWidth=width;});
review.getRange(`A8:X${last}`).format.rowHeight=54;
review.getRange(`C8:C${last}`).format.wrapText=true;
review.getRange(`L8:L${last}`).format.wrapText=true;
review.getRange(`Q8:X${last}`).format.wrapText=true;
review.getRange(`H8:U${last}`).format.fill='#FFF4D7';
review.getRange(`N8:O${last}`).setNumberFormat('yyyy-mm-dd');
for(const c of ['E','I','P']) review.getRange(`${c}8:${c}${last}`).setNumberFormat('0.00');
for(const c of ['B','F','J']) review.getRange(`${c}8:${c}${last}`).setNumberFormat('0');
review.getRange(`Y8:Y${last}`).format.columnWidth=32;
review.getRange(`Y8:Y${last}`).format.wrapText=true;
for(let r=8;r<=last;r++) review.getRange(`Y${r}`).formulas=[[`=IF(H${r}<>"verified","Not marked verified",IF(AND(ISNUMBER(I${r}),I${r}>=0,ISNUMBER(J${r}),J${r}>=1,MOD(J${r},1)=0,OR(K${r}="pack",K${r}="each",K${r}="kg",K${r}="l"),T${r}<>""),"Price fields complete","Fill price, qty, unit and text"))`]];
header(review,'A7:Y7');
review.tables.add(`A7:Y${last}`,true,'PriceReview');
// Keep editable-input colors distinct after the native table is created.
review.getRange(`H8:U${last}`).format.fill='#FFF4D7';
review.getRange(`H8:H${last}`).dataValidation={rule:{type:'list',values:['pending','verified','unresolved','not_an_offer']}};
review.getRange(`K8:K${last}`).dataValidation={rule:{type:'list',values:['pack','each','kg','l']}};
review.getRange(`M8:M${last}`).dataValidation={rule:{type:'list',values:['yes','no','unknown']}};
review.getRange(`H8:H${last}`).conditionalFormats.add('cellIs',{operator:'equal',formula:'"unresolved"',format:{fill:'#FCE7DD',font:{color:'#994424'}}});
review.freezePanes.freezeRows(7); review.freezePanes.freezeColumns(3);
manifest.records.forEach((r,i)=>hyperlink(review,`D${i+8}`,r.row.primary_url));

const pages=[...manifest.pages].sort((a,b)=>a.page-b.page), end=7+pages.length;
base(audit,`A1:G${end}`,'Check every leaflet page');
audit.getRange('A3').values=[['Compare the whole printed page with Review. Record products and prices that are missing entirely.']];
audit.getRange('A4').values=[['Mark checked only after inspecting the whole page. Missing-item notes are saved for the next parser-development pass.']];
audit.getRange('A5').values=[['These notes do not automatically create offers or passing price checks.']];
audit.getRange('A7:G7').values=[['Page ID','Page','Leaflet edition','Open leaflet','Page checked','Missing products and prices','Your notes']];
audit.getRange(`A8:G${end}`).values=pages.map(p=>[p.page_id,p.page,p.leaflet_title,p.primary_url,'no',null,null]);
[20,7,39,16,16,80,70].forEach((width,i)=>audit.getRange(`${col(i)}7:${col(i)}${end}`).format.columnWidth=width);
audit.getRange(`A8:G${end}`).format.rowHeight=54;
audit.getRange(`C8:C${end}`).format.wrapText=true;
audit.getRange(`E8:G${end}`).format.fill='#FFF4D7';
audit.getRange(`F8:G${end}`).format.wrapText=true;
audit.getRange(`E8:E${end}`).dataValidation={rule:{type:'list',values:['no','yes']}};
header(audit,'A7:G7');
audit.tables.add(`A7:G${end}`,true,'PageAudit');
audit.getRange(`E8:G${end}`).format.fill='#FFF4D7';
audit.freezePanes.freezeRows(7); audit.freezePanes.freezeColumns(2);
pages.forEach((p,i)=>hyperlink(audit,`D${i+8}`,p.primary_url));

const instructions=[
  ['Workflow','Open a leaflet link, match the product visually, then enter the correct values in the yellow cells. Save the workbook and return it in this chat, or use review-import.'],
  ['Source scope',`Collected ${manifest.observed_at.slice(0,10)}. Edition ${manifest.pages[0].leaflet_title}. Identical entries across Hamn, Vasa and Weda are grouped. All store URLs are preserved on Review.`],
  ['Rolling links','Store URLs can show a new leaflet next week. Check the edition before reviewing. The accompanying HTML report and manifest retain the captured text and snapshot IDs. Download the printed leaflet through its viewer while available.'],
  ['Review status','pending = not reviewed; verified = price checked and required fields filled; unresolved = cannot decide, explain in Notes; not_an_offer = a heading/fragment falsely identified as a product.'],
  ['Required for verified','Correct total SEK, Correct qty, Correct unit, and Printed price text are required. Other conditions are optional but valuable. Blank means not assessed, not zero or no.'],
  ['Correct total SEK','Enter the total price for the stated quantity, excluding additional deposit. Use a dot or comma decimal. Do not enter savings, comparison prices or 30-day historical prices.'],
  ['Correct qty / unit','Use positive whole-number quantities. Units: pack, each, kg or l. 69.90 per kg: total 69.90, qty 1, unit kg. Two packs for 50: total 50.00, qty 2, unit pack.'],
  ['Additional tiers','For 1 for 17.90 or 3 for 45, use primary total 45.00 and qty 3, then Additional tiers = 1:17.90. Multiple extra tiers use semicolons. They share the primary conditions; record different membership conditions in Notes instead.'],
  ['Printed price text','Copy the expression you see in the leaflet, including quantity and unit, e.g. 2 FÖR 50:00. Layout notes explain which price belongs to which product.'],
  ['WillysPlus / dates','Enter yes, no or unknown for membership. Use item-specific dates as yyyy-mm-dd or ordinary Excel dates. Leave unknown dates blank; do not assume booklet dates apply to every item.'],
  ['Deposit / purchase limit','Extra deposit total SEK is the additional deposit for your stated quantity. Blank means unknown; zero means none. Copy purchase limits as printed.'],
  ['Issue type / notes','Suggested issue labels: reversed_digits, split_digits, wrong_product_link, multiple_prices, wrong_title, correct. Explain price position, product image or column in Notes.'],
  ['Page audit','Check each full printed page for items absent from Review. Enter each omitted product, price, quantity, unit and conditions in Missing products and prices. These notes require follow-up development and structured tests.'],
  ['After you return this file','The importer stores your answers with their exact source text. review-check compares the current automatic parser against those answers. We then change general parsing rules and rerun all reviewed cases.'],
  ['What importing does','It creates reference labels only. It does not train a model, overwrite source data, change displayed app prices or prove that all products are covered.'],
  ['Keep unchanged','Do not change Review IDs, Page IDs or source columns. You may sort and filter. Keep review-manifest.json unchanged beside the completed workbook. Do not enter formulas in yellow inputs.'],
  ['Partial reviews','Review a few rows or pages at a time. Pending rows do not erase prior labels. Reimporting the same answers creates no duplicates. Mark edited incomplete rows unresolved, not pending.'],
];
base(guide,`A1:B${instructions.length+6}`,'How to review and improve the parser');
guide.getRange('A4:B4').values=[['Field or step','What to do']]; header(guide,'A4:B4');
guide.getRange(`A5:B${instructions.length+4}`).values=instructions;
guide.getRange('A4:A22').format.columnWidth=30;
guide.getRange('B4:B22').format.columnWidth=110;
guide.getRange('A5:B22').format.wrapText=true;
guide.getRange('A5:B22').format.rowHeight=64;
guide.getRange('A5:A22').format.font.bold=true;

wb.recalculate();
console.log((await wb.inspect({kind:'region',sheetId:'Review',range:'A4:K9',maxChars:2000,tableMaxRows:6,tableMaxCols:11})).ndjson);
// Verify the live summary updates without leaving test inputs in the delivered file.
review.getRange('H8').values=[['verified']]; wb.recalculate();
if(review.getRange('E4').values[0][0]!==0) throw new Error('Incomplete row counted as complete');
review.getRange('I8:K8').values=[[69.9,1,'kg']]; review.getRange('T8').values=[['69:90 per kg']]; wb.recalculate();
if(review.getRange('E4').values[0][0]!==1) throw new Error('Complete price inputs not counted');
review.getRange('H8').values=[['pending']]; wb.recalculate();
review.getRange('I8:K8').clear({applyTo:'contents'}); review.getRange('T8').clear({applyTo:'contents'});
wb.recalculate();
if(review.getRange('E4').values[0][0]!==0) throw new Error('Summary did not reset');
for(const [sheetName,range,file] of [['Review','A1:K11','review-preview.png'],['Page audit','A1:F10','audit-preview.png'],['Guide','A1:B9','guide-preview.png']]) {
  const preview=await wb.render({sheetName,range,scale:1.3,format:'png'});
  await fs.writeFile(path.join(out,file),new Uint8Array(await preview.arrayBuffer()));
}
await (await SpreadsheetFile.exportXlsx(wb)).save(path.join(out,'price-review.xlsx'));
console.log('Exported price-review.xlsx');
