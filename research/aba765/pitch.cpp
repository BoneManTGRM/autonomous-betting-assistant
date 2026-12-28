#include <iostream>
#include <algorithm>
#include <cstdint>
using namespace std;
uint64_t seed;
double u(){seed^=seed<<13;seed^=seed>>7;seed^=seed<<17;return (seed>>11)*0x1p-53;}
struct Card {double mix[3],load,b[9][3],p[9][3];};
struct State {int count=0,runs=0,order=0,limit=78+int(u()*26);};
void half(Card &c,State &s,int inning,int walkoff){
 int outs=0,base=0;
 while(outs<3 && s.runs<walkoff){
  int i=s.order++%9, balls=0,strikes=0,prev=-1;
  bool relief=s.count>=s.limit||inning>=8;
  for(;;){
   ++s.count;double r=u(),fast=relief?.52:c.mix[0];
   fast=clamp(fast+(balls>strikes?.08:0)-(strikes==2?.09:0),.03,.94);
   int k=r<fast?0:r<fast+(1-fast)*(relief?.60:c.mix[1]/(1-c.mix[0]))?1:2;
   double adj=c.b[i][k]+(relief?c.load:c.p[i][k]+.0007*max(0,s.count-65))+(k==prev?.01:0);
   prev=k;double v=u();
   if(v<.343){
    if(++balls<4)continue;
    if(base==7)s.runs++;
    base|=base+1;base&=7;break;
   }
   if(v<.60-.16*adj){if(++strikes<3)continue;outs++;break;}
   if(v<.798-.16*adj){if(strikes<2)strikes++;continue;}
   if(u()>clamp(.324+.77*adj,.12,.62)){outs++;break;}
   double q=u();int n=q<.145?4:q<.16?3:q<.36?2:1;
   int next=0;
   for(int j=2;j>=0;j--)if(base&(1<<j)){
    int dest=j+n;
    if((n==1&&j==1&&u()<.55)||(n==2&&j==0&&u()<.42))dest++;
    if(dest>=3)s.runs++;else next|=1<<dest;
   }
   if(n==4)s.runs++;else next|=1<<(n-1);
   base=next;break;
  }
 }
}
int main(){
 int pk;Card c[2];const int N=5000;
 while(cin>>pk){
  seed=uint64_t(pk)*764+1;
  for(auto &t:c){for(double &x:t.mix)cin>>x;cin>>t.load;
   for(int i=0;i<9;i++){for(auto &x:t.b[i])cin>>x;for(auto &x:t.p[i])cin>>x;}}
  for(int sim=0;sim<N;sim++){
   State a,h;
   for(int j=1;j<=9;j++){
    half(c[0],a,j,1000);half(c[1],h,j,j==9?a.runs+1:1000);
    if(j==9&&h.runs==a.runs)(u()<.51?h:a).runs++;
    if(j==1||j==5||j==9){cout.put(char(a.runs));cout.put(char(h.runs));}
   }
  }
 }
}
