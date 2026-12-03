/* Полный состав читается на странице самого заказа, а не по трём превью списка. */
(() => {
  'use strict';
  const text = value => String(value || '').replace(/[\u200b\ufeff]/g,'').replace(/\s+/g, ' ').trim();
  function visibleComposition(value) {
    const raw=String(value||'').replace(/[\u200b\ufeff]/g,'').replace(/\r\n?/g,'\n')
      .split('\n').filter(line=>text(line)!=='Чат').join('\n');
    // На текущей странице Avito не все названия являются ссылками, а фото могут
    // не иметь alt. Читаем именно блок «Заказ» до итогов, а не меню/рекомендации.
    const block=raw.match(/(?:^|\n)\s*Заказ\s*\n([\s\S]*?)(?:\n\s*Стоимость\s*:?\s*(?:\n|$))/i)?.[1];
    if(!block)return [];
    const result=[];
    const prices=/(?:^|\s)(\d{1,5})\s*[×xх*]\s*\d[\d\s.,]*\s*₽/gi;
    let previous=0;
    for(const match of block.matchAll(prices)) {
      const title=text(block.slice(previous,match.index)),amount=Number(match[1]);
      if(!title||title.length>500||amount<1||amount>10000)return [];
      result.push({title,quantity:amount,listing_id:''});
      previous=match.index+match[0].length;
    }
    // Посторонний хвост означает, что следующий товар ещё не отрисован полностью.
    if(text(block.slice(previous)))return [];
    return result;
  }
  function roots() {
    const result=[document];
    for(let i=0;i<result.length;i++) for(const node of result[i].querySelectorAll('*'))
      if(node.shadowRoot)result.push(node.shadowRoot);
    return result;
  }
  const query=(selector,scopes=roots())=>scopes.flatMap(root=>Array.from(root.querySelectorAll(selector)));
  function rowComposition(scopes=roots()) {
    const price=/^(\d{1,5})\s*[×xх*]\s*\d[\d\s.,]*\s*₽$/i;
    const candidates=query('*',scopes).filter(node=>
      !/^(SCRIPT|STYLE|BUTTON)$/.test(node.tagName)&&node.textContent.length<=100&&
      node.getClientRects().length&&price.test(text(node.innerText||node.textContent)));
    // Оставляем внутренний ценовой блок: вложенные span не удваивают товар.
    const markers=candidates.filter(node=>!candidates.some(other=>other!==node&&node.contains(other)));
    const heading=query('h1,h2,h3,h4,h5',scopes).find(node=>text(node.innerText)==='Заказ');
    const ending=query('h1,h2,h3,h4,h5',scopes).find(node=>text(node.innerText)==='Стоимость');
    const result=[];
    for(const marker of markers) {
      if(heading&&!(heading.compareDocumentPosition(marker)&4))continue;
      if(ending&&!(marker.compareDocumentPosition(ending)&4))continue;
      const amount=Number(text(marker.innerText||marker.textContent).match(price)[1]);
      if(amount<1||amount>10000)continue;
      for(let row=marker.parentElement,depth=0;row&&depth<8;row=row.parentElement,depth++) {
        if(markers.some(other=>other!==marker&&row.contains(other)))break;
        const parts=[];
        function collect(node) {
          if(node===marker)return;
          if(node.nodeType===3){if(text(node.textContent)!=='Чат')parts.push(node.textContent);return;}
          if(node.nodeType!==1||/^(SCRIPT|STYLE|SVG|BUTTON|INPUT|SELECT|TEXTAREA|IMG)$/.test(node.tagName))return;
          if(text(node.innerText||node.textContent)==='Чат')return;
          const block=/^(DIV|P|H[1-6]|LI|ARTICLE|SECTION)$/.test(node.tagName);
          if(block)parts.push(' ');
          for(const child of node.childNodes)collect(child);
          if(block)parts.push(' ');
        }
        collect(row);
        const title=text(parts.join(''))||text(row.querySelector('img[alt]')?.alt);
        if(!title)continue;
        if(title.length>500||price.test(title)||/^(?:Заказ|Стоимость)$/.test(title))break;
        const ids=[...new Set(Array.from(row.querySelectorAll('a[href]')).map(a=>listingId(a.getAttribute('href'))).filter(Boolean))];
        result.push({title,quantity:amount,listing_id:ids.length===1?ids[0]:''});
        break;
      }
    }
    return result;
  }
  function listingId(href) {
    try {
      const url=new URL(href,location.href);
      if(url.protocol!=='https:'||!['avito.ru','www.avito.ru','m.avito.ru'].includes(url.hostname))return '';
      return url.pathname.match(/_(\d{5,20})$/)?.[1]||'';
    } catch {return '';}
  }
  function quantity(node) {
    for(let current=node,depth=0;current&&depth<5;current=current.parentElement,depth++){
      const photos=current.querySelectorAll('img[alt]');
      if(photos.length>1)break;
      // В inline-разметке innerText может склеить название и «3 шт.» без пробела.
      // Отдельная подпись количества надёжнее общего текста контейнера.
      const labels=[...current.querySelectorAll('*')].filter(node=>!node.children.length)
        .map(node=>text(node.innerText||node.textContent).match(/^(\d{1,5})\s*(?:шт\.?|штук(?:и|а)?)$/i)?.[1]).filter(Boolean);
      const exact=[...new Set(labels)].map(Number);
      if(exact.length===1&&exact[0]>0&&exact[0]<=10000)return exact[0];
      const value=text(current.innerText||current.textContent);
      const matches=[...value.matchAll(/(?:^|\s)(\d{1,5})\s*(?:шт\.?|штук(?:и|а)?)(?=\s|$|[·×])/gi)];
      if(matches.length===1){const result=Number(matches[0][1]);if(result>0&&result<=10000)return result;}
    }
    return 1;
  }
  function read(orderId,expectedCount) {
    if(!/^\d{1,64}$/.test(orderId)||location.pathname.replace(/\/$/,'')!=='/orders/'+orderId)
      return {ok:false,message:'Открыта другая страница заказа Avito.'};
    const scopes=roots(),entries=new Map();
    for(const link of query('a[href]',scopes)){
      const id=listingId(link.getAttribute('href'));
      if(!id)continue;
      const title=text(link.querySelector('img[alt]')?.alt||link.innerText||link.textContent);
      if(!title||title.length>500)continue;
      const previous=entries.get(id),item={listing_id:id,title,quantity:quantity(link)};
      if(previous)item.quantity=Math.max(previous.quantity,item.quantity);
      if(!previous||item.title.length>previous.title.length)entries.set(id,item);
      else previous.quantity=item.quantity;
    }
    let items=Array.from(entries.values());
    // Разметка Avito без ссылок: используем только именованные товарные фото
    // внутри основного содержимого. Аватары, логотипы и отправительный QR исключены.
    if(!items.length){
      const mains=query('main, [role="main"], [data-marker="order-details"], [data-marker="order-items"]',scopes);
      const photos=query('img[alt]',mains.length?mains:scopes);
      const seen=new Set();
      for(const photo of photos){
        const title=text(photo.alt);
        if(title.length<4||title.length>500||/^(?:аватар|avatar|logo|логотип|фото профиля|qr|штрихкод|раздел\b)/i.test(title))continue;
        const key=title+'|'+(photo.currentSrc||photo.getAttribute('src'));
        if(seen.has(key))continue;seen.add(key);
        items.push({title,quantity:quantity(photo),listing_id:''});
      }
    }
    const body=document.body?.innerText||'';
    const declared=text(body).match(/(?:в заказе|состав заказа|Стоимость)\s*[:·]?\s*(\d+)\s*товар(?:ов|а)?(?=\s|$|[·,.])/i);
    const count=Number.isSafeInteger(expectedCount)&&expectedCount>0?expectedCount:declared?Number(declared[1]):null;
    const visible=visibleComposition(body);
    const rows=rowComposition(scopes);
    for(const item of visible) {
      const linked=Array.from(entries.values()).filter(entry=>text(entry.title).toLocaleLowerCase('ru')===item.title.toLocaleLowerCase('ru'));
      if(linked.length===1)item.listing_id=linked[0].listing_id;
    }
    const total=list=>list.reduce((sum,item)=>sum+item.quantity,0);
    if(visible.length&&(total(visible)===count||total(visible)>total(items)))items=visible;
    if(rows.length&&(total(rows)===count||total(rows)>total(items)))items=rows;
    const units=total(items);
    if(!items.length||items.length>100||count===null||units!==count)
      return {ok:false,message:`Прочитано ${units} из ${count??'неизвестного количества'} товаров. По строкам: ${rows.length}, по тексту: ${visible.length}. Проверьте, что весь состав заказа загружен.`};
    return {ok:true,order_id:orderId,items,expected_count:count};
  }
  function reveal() {
    // Только раскрытие состава в нашей временной вкладке, без действий с заказом.
    const expand=query('button, [role="button"]').find(node=>
      /^(?:показать (?:все|ещ[её]) товары|ещ[её] \d+ товар(?:а|ов)?|все товары)(?:\s*\(\d+\))?$/i.test(text(node.innerText||node.textContent)));
    if(expand)expand.click();
    else window.scrollTo(0,document.documentElement.scrollHeight);
  }
  globalThis.ResourceAvitoOrderProducts={read,listingId,reveal,visibleComposition,rowComposition};
})();
