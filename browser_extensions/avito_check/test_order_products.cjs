const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const context=vm.createContext({URL,location:{href:'https://www.avito.ru/orders/123'},document:{}});
vm.runInContext(fs.readFileSync(path.join(__dirname,'order-products.js'),'utf8'),context);
const read=context.ResourceAvitoOrderProducts.visibleComposition;

const withChats='Заказ\n'+Array.from({length:9},(_,n)=>`Игра ${n+1}\n1 × 3190 ₽\nЧат`).join('\n')+'\nСтоимость\n9 товаров';
assert.equal(read(withChats).length,9,'Кнопки Чат не должны отбрасывать весь состав');
assert.equal(read(withChats)[1].title,'Игра 2','Чат не является частью названия следующего товара');

for(const count of [5,9]) {
  const rows=Array.from({length:count},(_,n)=>`Товар ${n+1} PS5 (диск новый)\n${n===2?3:1} × ${n+1} 000,00 ₽`);
  const source='Меню\nЗаказы\nКак отправить заказ\nЗаказ\n\n'+rows.join('\n\n')+'\nСтоимость\n'+(count+2)+' товаров\nКомиссия\n1 × 900 ₽';
  const result=read(source);
  assert.equal(result.length,count);
  assert.equal(result[2].quantity,3);
  assert.equal(result.at(-1).title,`Товар ${count} PS5 (диск новый)`);
  assert.equal(result.reduce((sum,item)=>sum+item.quantity,0),count+2);
  assert.equal(result.every(item=>item.listing_id===''),true);
}
assert.equal(read('Заказ\nИгра\n1 × 3190 ₽\nТовар без цены\nСтоимость\n2 товара').length,0);
assert.equal(read('В меню\nИгра\n1 × 3190 ₽\nСтоимость\n1 товар').length,0);
assert.equal(read('Заказ\nИгра\n1 × 3190 ₽').length,0);
assert.equal(read('Заказ\nИгра\n10001 × 3190 ₽\nСтоимость\n10001 товар').length,0);
assert.equal(read('Заказ\nИгра\u200b\n2\n×\n3 190 ₽\nСтоимость\n2 товара')[0].quantity,2);
console.log('Avito order composition: visible order block, × quantities, 5/9 products and incomplete text guards OK');
